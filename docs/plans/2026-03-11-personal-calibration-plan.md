# Personal Calibration Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Add a personal calibration workflow that learns breathing and hold thresholds from the current user before formal acquisition.

**Architecture:** Introduce a small calibration state machine and pure helper functions in `python/Export_gui.py` so threshold learning can be tested without BLE hardware. The GUI will expose a calibration button and status text, while the acquisition pipeline feeds live force samples into the calibrator until it produces a per-user profile that the runtime state classifier uses.

**Tech Stack:** Python 3, Tkinter, unittest, PyInstaller

---

### Task 1: Add failing tests for calibration analysis helpers

**Files:**
- Modify: `python/tests/test_export_gui_connection.py`
- Modify: `python/Export_gui.py`

**Step 1: Write the failing test**

Add tests for:
- breathing auto-complete when enough stable cycles are observed
- hold auto-complete after the user begins hold and respiration resumes
- calibrated thresholds overriding defaults in state classification

**Step 2: Run test to verify it fails**

Run: `python -m unittest C:\Users\ROG\Desktop\Godirect\python\tests\test_export_gui_connection.py`
Expected: FAIL because calibration helpers do not exist yet.

**Step 3: Write minimal implementation**

Add pure helpers and a calibration session object in `python/Export_gui.py`.

**Step 4: Run test to verify it passes**

Run the unittest command again.

### Task 2: Add failing tests for GUI calibration controls

**Files:**
- Modify: `python/tests/test_export_gui_connection.py`
- Modify: `python/Export_gui.py`

**Step 1: Write the failing test**

Add tests for:
- calibration start resets state and updates button/status text
- calibration session completion stores a calibration profile summary

**Step 2: Run test to verify it fails**

Run the unittest command and confirm GUI calibration tests fail first.

**Step 3: Write minimal implementation**

Add a calibration button, status text, and methods to start breathing capture, begin hold capture, and finalize profile.

**Step 4: Run test to verify it passes**

Run the unittest command again.

### Task 3: Wire calibration into live sample processing

**Files:**
- Modify: `python/Export_gui.py`
- Test: `python/tests/test_export_gui_connection.py`

**Step 1: Write the failing test**

Add a test proving `classify_force_state()` uses calibrated thresholds when provided.

**Step 2: Run test to verify it fails**

Run the unittest command.

**Step 3: Write minimal implementation**

Pass the active calibration profile into classification and update calibration state from incoming samples.

**Step 4: Run test to verify it passes**

Run the unittest command again.

### Task 4: Verify and rebuild

**Files:**
- Output: `python/dist/Export_gui.exe`

**Step 1: Run tests**

Run: `python -m unittest C:\Users\ROG\Desktop\Godirect\python\tests\test_export_gui_connection.py`

**Step 2: Run syntax verification**

Run: `python -m py_compile C:\Users\ROG\Desktop\Godirect\python\Export_gui.py`

**Step 3: Rebuild executable**

Run: `pyinstaller --clean --noconfirm Export_gui.spec`

**Step 4: Smoke test**

Start the rebuilt exe briefly and verify the process remains alive.
