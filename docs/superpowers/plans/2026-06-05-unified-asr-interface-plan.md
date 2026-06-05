# PR1: Unified ASR Engine Interface — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add `current_partial`, `is_connected`, `buffer_duration` properties and `set_error_callback` to the ASR ABC base class, implement them in SAPI engine, and remove `hasattr` conditional checks in the orchestrator.

**Architecture:** Treat the ABC as the contract layer — add non-abstract properties with sensible defaults so any engine that doesn't implement them returns neutral values instead of raising `AttributeError`. SAPI engine gains the three missing properties but remains a no-op for `buffer_duration` (it manages its own mic).

**Tech Stack:** Python 3.10+, no new dependencies

---

### Task 1: Add properties + set_error_callback to ASREngine ABC

**Files:**
- Modify: `src/asr/engine.py`

- [ ] **Step 1: Add properties and error callback to ABC**

Replace the `ASREngine.__init__` and add properties after the abstract methods. Edit `src/asr/engine.py`:

At line 30, in `__init__`, add `self._on_error = None`:

```python
    def __init__(self):
        self._on_segment: Optional[Callable[[ASRSegment], None]] = None
        self._on_partial: Optional[Callable[[str], None]] = None
        self._running = False
        self._on_error: Optional[Callable[[str], None]] = None
```

After the `_emit_partial` method (line 76), insert the three properties and `set_error_callback` before the class ends:

```python
    # ── Common properties (may be overridden by engines) ──────

    @property
    def current_partial(self) -> str:
        """Current intermediate (unfinalized) recognition text.

        Engines that support partial recognition should override this.
        Default returns empty string.
        """
        return ""

    @property
    def is_connected(self) -> bool:
        """Whether the engine is currently connected to its backend.

        Default returns ``self._running``, which works for local engines
        (SAPI) and is overridden by networked engines (iFlytek).
        """
        return self._running

    @property
    def buffer_duration(self) -> float:
        """Duration (seconds) of audio buffered but not yet recognized.

        Engines that buffer audio internally should override this.
        Default returns 0.0.
        """
        return 0.0

    def set_error_callback(self, callback: Callable[[str], None]):
        """Register a callback for non-fatal engine errors.

        Args:
            callback: Called with an error message string.
        """
        self._on_error = callback
```

- [ ] **Step 2: Verify existing tests still pass**

Run: `pytest tests/test_asr_engine.py tests/test_sapi_engine.py -v`
Expected: All existing tests PASS (ABC changes are additive)

- [ ] **Step 3: Commit**

```bash
git add src/asr/engine.py
git commit -m "feat(asr): add current_partial, is_connected, buffer_duration, set_error_callback to ABC"
```

---

### Task 2: Implement missing properties in WindowsSAPIEngine

**Files:**
- Modify: `src/asr/sapi_engine.py`

- [ ] **Step 1: Add `_last_text` cache to SAPI `__init__`**

In `src/asr/sapi_engine.py`, find the `__init__` method (line 40). Add `self._last_text: str = ""` after the `self._segment_start` line (line 55):

```python
        # Segment timestamp tracking
        self._segment_start: float = 0.0
        self._last_text: str = ""      # cache for current_partial property
```

- [ ] **Step 2: Update `_handle_recognition` to cache `_last_text`**

In `_handle_recognition` (line 284), add `self._last_text = text` after stripping the phrase text. The method should look like:

```python
    def _handle_recognition(self, phrase_text: str):
        """Called from the COM event sink thread when SAPI recognizes speech.

        Args:
            phrase_text: The recognized text string from SAPI.
        """
        if not phrase_text or not phrase_text.strip():
            return

        text = phrase_text.strip()
        self._last_text = text
        elapsed = time.perf_counter() - self._segment_start

        # Emit as partial first, then as finalized segment
        self._emit_partial(text)

        segment = ASRSegment(
            text=text,
            start_time=max(0, elapsed - 3.0),  # rough estimate
            end_time=elapsed,
            is_final=True,
            confidence=0.7,  # SAPI doesn't give fine-grained confidence
        )
        self._emit_segment(segment)
        logger.debug("SAPI recognized: %s", text[:80])
```

The only change is inserting `self._last_text = text` after `text = phrase_text.strip()`.

- [ ] **Step 3: Add three properties after `set_error_callback`**

In `src/asr/sapi_engine.py`, after the `set_error_callback` method (line 128), insert:

```python
    # ── ASREngine common properties ───────────────────────────────

    @property
    def current_partial(self) -> str:
        """Current intermediate recognition text (SAPI only has finals).

        SAPI emits finalized dictation results — there are no partials.
        Returns the last-recognized text, or empty string if none yet.
        """
        return self._last_text

    @property
    def is_connected(self) -> bool:
        """Whether the SAPI COM recognizer is active.

        SAPI is a local COM object with no network connection, so
        ``_running`` is the correct proxy.
        """
        return self._running

    @property
    def buffer_duration(self) -> float:
        """SAPI manages its own microphone — no buffered audio."""
        return 0.0
```

- [ ] **Step 4: Verify SAPI unit tests pass**

Run: `pytest tests/test_sapi_engine.py -v`
Expected: All 10 tests PASS

- [ ] **Step 5: Commit**

```bash
git add src/asr/sapi_engine.py
git commit -m "feat(sapi): implement current_partial, is_connected, buffer_duration properties"
```

---

### Task 3: Remove `hasattr` guard from orchestrator

**Files:**
- Modify: `src/pipeline/orchestrator.py`

- [ ] **Step 1: Remove the conditional check**

In `src/pipeline/orchestrator.py`, line 162-163, replace:

```python
            if hasattr(self.streaming_asr, 'set_error_callback'):
                self.streaming_asr.set_error_callback(self._handle_error)
```

with the unconditional:

```python
            self.streaming_asr.set_error_callback(self._handle_error)
```

- [ ] **Step 2: Verify tests pass**

Run: `pytest tests/ -v`
Expected: All tests PASS (test_pipeline, test_asr_engine, test_sapi_engine)

- [ ] **Step 3: Commit**

```bash
git add src/pipeline/orchestrator.py
git commit -m "refactor(pipeline): remove hasattr guard for set_error_callback (now in ABC)"
```

---

## Verification

After all tasks complete, run the full test suite:

```bash
pytest tests/ -v
```

Expected: All 30+ tests pass. No warnings, no regressions.

## Rollback

To revert this PR: `git revert <merge-commit>` — all changes are additive (ABC additions, new properties, cache field) with no data migration or config changes.
