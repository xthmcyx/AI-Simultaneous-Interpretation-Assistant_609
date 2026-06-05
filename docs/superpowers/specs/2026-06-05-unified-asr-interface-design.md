# PR1: Unified ASR Engine Interface

**Date:** 2026-06-05
**Status:** Approved
**PR Scope:** Single PR — align ASR engine interfaces

## Goal

Eliminate conditional checks (`hasattr`) in the pipeline orchestrator and
ensure both `IFlytekRTASREngine` and `WindowsSAPIEngine` present a consistent
surface to upstream consumers.

## Non-Goals

- Fixing robustness bugs (thread safety, reconnect logic, error recovery) — PR2/PR3
- Adding new tests — PR4/PR5
- Adding new features (SAPI aggregation buffer, multi-language SAPI) — future work
- Changing the ABC method signatures (backward compatible)

## Architecture

### Changes to `src/asr/engine.py` (ABC)

Add three optional property declarations and `set_error_callback` to the base class:

```python
class ASREngine(ABC):
    @abstractmethod
    def start(self): ...
    @abstractmethod
    def stop(self): ...
    @abstractmethod
    def process_audio(self, audio): ...

    # ── New: properties that all engines SHOULD implement ──

    @property
    def current_partial(self) -> str:
        """Current intermediate (unfinalized) recognition text."""
        return ""

    @property
    def is_connected(self) -> bool:
        """Whether the engine is currently connected to its backend."""
        return self._running

    @property
    def buffer_duration(self) -> float:
        """Duration (seconds) of audio buffered but not yet recognized."""
        return 0.0

    def set_error_callback(self, callback):
        """Register a callback for non-fatal engine errors."""
        self._on_error = callback
```

These are *non-abstract* with sensible defaults — engines that don't support
a property return a neutral value instead of raising `AttributeError`.

### Changes to `src/asr/sapi_engine.py`

| Item | Change |
|------|--------|
| `current_partial` | New property — returns cached last-recognized text |
| `is_connected` | New property — returns `self._running` (SAPI is local COM) |
| `buffer_duration` | New property — returns `0.0` (SAPI manages own mic) |
| `_handle_recognition` | Update `_last_text` cache when recognition fires |
| `__init__` | Add `self._last_text: str = ""` cache field |

### Changes to `src/asr/iflytek_engine.py`

No changes needed. The engine already has `current_partial`, `is_connected`,
`buffer_duration`, and `set_error_callback`.

### Changes to `src/pipeline/orchestrator.py`

Line 162 — replace:
```python
if hasattr(self.streaming_asr, 'set_error_callback'):
    self.streaming_asr.set_error_callback(self._handle_error)
```
with unconditional:
```python
self.streaming_asr.set_error_callback(self._handle_error)
```

Line 417 — the SAPI branch already calls `collect_results()` unconditionally;
no change needed here since both engines implement it (SAPI returns `[]`,
iFlytek returns queued segments).

### Changes to `src/gui/workers.py`

Verify no `hasattr` checks exist. If any indirect dependency on engine
interface differences exists, normalize it.

## Modified Files

| File | Change |
|------|--------|
| `src/asr/engine.py` | Add `current_partial`, `is_connected`, `buffer_duration`, `set_error_callback` to ABC |
| `src/asr/sapi_engine.py` | Implement `current_partial`, `is_connected`, `buffer_duration`; cache last text |
| `src/pipeline/orchestrator.py` | Remove `hasattr` guard for `set_error_callback` |

## Technical Details

### Why `set_error_callback` belongs in the ABC

Both engines already implement it. Having it in the base class means upstream
code can call it without `hasattr` guards. Engines that don't need it just
store the callback and never call it — the default `self._on_error = None`
in `__init__` means no crash.

### SAPI `is_connected` semantics

SAPI is a local COM object — there's no network connection. If `_running` is
True, the COM object exists and is pumping messages. If the COM object
crashes, `_running` gets set to False. So `_running` is the correct proxy for
"is connected."

### Backward compatibility

All properties have defaults in the ABC, so any third-party engine that
extends `ASREngine` without implementing them will get neutral fallback
values instead of `AttributeError`.

## Rollout

1. Edit `src/asr/engine.py` — add properties + error callback to ABC
2. Edit `src/asr/sapi_engine.py` — implement properties, cache last text
3. Edit `src/pipeline/orchestrator.py` — remove `hasattr` guard
4. Run existing tests: `pytest tests/ -v`
5. Merge — verify pipeline starts with both engine types

## Risks

- Low risk. Changes are additive — emergency rollback is a single revert.
- The only behavior change is SAPI engine now caches `_last_text`, which is
  a read-only property with no side effects.
