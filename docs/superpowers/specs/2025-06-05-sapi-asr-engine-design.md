# Windows SAPI Speech Recognition Engine

**Date:** 2025-06-05  
**Status:** Approved  
**PR Scope:** Single PR — add Windows SAPI ASR engine

## Goal

Add a free, offline ASR option using Windows built-in SAPI (Speech API) dictation,
so the full pipeline (audio → ASR → translation → subtitle) can function without
any cloud ASR credentials.

## Non-Goals

- macOS Speech framework (separate PR)
- High accuracy (SAPI is noticeably worse than iFlytek)
- Custom audio routing (SAPI manages its own microphone)

## Architecture

### New file: `src/asr/sapi_engine.py`

```
class WindowsSAPIEngine(ASREngine):
    """ASR engine backed by Windows SAPI dictation (COM).

    Manages its own microphone input — feed_audio() / process_audio()
    are no-ops. Recognition results arrive on a COM background thread
    and are emitted through the standard ASREngine callbacks.
    """
```

Internal flow:

```
Windows Mic → SAPI InprocRecognizer (COM)
                   │
                   ▼
         COM Event Sink (OnRecognition)
                   │
              (queue)
                   │
    _emit_partial() / _emit_segment()
```

### Modified files

| File | Change |
|------|--------|
| `src/asr/sapi_engine.py` | **NEW** — WindowsSAPIEngine implementation |
| `src/pipeline/orchestrator.py` | Replace hard-coded `IFlytekRTASREngine()` with factory that reads `config.asr_engine` |
| `src/gui/settings_dialog.py` | Add ASR engine combo box (`iflytek` / `sapi`) in audio tab |
| `config/default_config.yaml` | No change needed (`asr.engine` field already exists) |
| `src/config.py` | No change needed (already has `asr_engine` property) |
| `tests/test_sapi_engine.py` | **NEW** — unit tests for lifecycle and no-op feed_audio |

### ASR engine factory (in orchestrator)

```python
def _create_asr_engine(self):
    engine_type = config.asr_engine
    if engine_type == "iflytek":
        # existing code
        return IFlytekRTASREngine(...)
    elif engine_type == "sapi":
        return WindowsSAPIEngine(language=config.asr_language)
    else:
        raise ValueError(f"Unknown ASR engine: {engine_type}")
```

## Technical Details

### SAPI COM integration

- `win32com.client.Dispatch("SAPI.SpInprocRecognizer")` for in-process recognition
- Dictation grammar (free-form speech, not command phrases)
- Language: en-US (LCID 1033) — Windows 10/11 ships with English recognition pre-installed
- COM message pump runs on a daemon thread by calling `pythoncom.PumpWaitingMessages()`
- `WithEvents` for callback-based recognition results

### Thread safety

- Recognition callbacks fire on the COM thread
- Results are pushed to the parent callbacks (`_emit_segment` / `_emit_partial`)
- Qt slot-connected callbacks are thread-safe via PyQt6 signal/slot system

### Error handling

- Import error: `pywin32` not installed → clear message with install instructions
- Non-Windows platform: ValueError with "SAPI engine is only available on Windows"
- Missing language pack: caught COM exception with guidance to install English speech recognition

### Limitations (documented)

- Only recognizes English (`en_us`)
- Accuracy is worse than iFlytek (no cloud model)
- Cannot use system audio loopback — microphone only
- SAPI manages its own mic, so our AudioCapture remains unused when SAPI is active

## Configuration

```yaml
asr:
  engine: sapi         # ← user selects in Settings GUI
  language: en_us      # SAPI language (en_us only)
```

Env override: `ASR_ENGINE=sapi`

## Dependencies

- `pywin32` (new dependency for SAPI COM access)
- Already present: `numpy` (for type annotations in abstract class compatibility)

## Rollout

1. Add `pywin32` to `requirements.txt`
2. Add `sapi_engine.py`
3. Wire factory in `orchestrator.py`
4. Add `asr_engine_combo` to settings dialog (audio tab)
5. Preserve `iflytek` as default — SAPI is opt-in

## Risks

- SAPI dictation accuracy may be too poor for practical use — acceptable, this is about getting the pipeline flowing end-to-end without cloud credentials
- Windows 11 dictation sometimes returns short/choppy segments — may need an aggregation buffer in a follow-up PR
