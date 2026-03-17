# Hold Window, Folder Access, and Plot Coloring Implementation Plan

> **For Claude:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Improve hold-breath detection with a 0.5 second low-volatility window, add a GUI action to open the export folder, and add optional phase-colored markers to the live plot.

**Architecture:** Keep BLE connection behavior unchanged. Extract state classification into a small helper so the data-processing thread can evaluate inhale/exhale/hold from recent samples, and append state-tagged plot points for the GUI. Add one GUI button and one checkbox, then update plotting code to render either a plain line or colored phase markers from the same queue.

**Tech Stack:** Python 3, Tkinter, matplotlib, unittest, PyInstaller

---

### Task 1: Add failing tests for low-volatility hold classification

**Files:**
- Modify: `python/tests/test_export_gui_connection.py`
- Modify: `python/Export_gui.py`

**Step 1: Write the failing test**

Add tests that call a new pure helper with recent force samples and previous average:

```python
def test_classify_force_state_returns_hold_for_low_volatility_window():
    samples = [0.42] * 10
    state, average, hold_count = export_gui.classify_force_state(
        samples=samples,
        previous_average=0.42,
        current_state="前进",
        hold_count=9,
    )
    assert state == "屏住呼吸"
```

**Step 2: Run test to verify it fails**

Run: `python -m unittest C:\Users\ROG\Desktop\Godirect\python\tests\test_export_gui_connection.py`
Expected: FAIL because helper does not exist yet.

**Step 3: Write minimal implementation**

Create a helper in `python/Export_gui.py` that:
- Computes current average from the last 3 points
- Computes low-volatility window range from the last 10 points
- Returns inhale, exhale, hold, or current/idle state

**Step 4: Run test to verify it passes**

Run: `python -m unittest C:\Users\ROG\Desktop\Godirect\python\tests\test_export_gui_connection.py`
Expected: PASS for the new classification tests.

### Task 2: Add failing tests for folder opening action

**Files:**
- Modify: `python/tests/test_export_gui_connection.py`
- Modify: `python/Export_gui.py`

**Step 1: Write the failing test**

Add a test for a new helper that opens the export directory:

```python
def test_open_export_folder_uses_export_path_directory_when_available():
    app = export_gui.ExportApp.__new__(export_gui.ExportApp)
    app.export_path_var = mock.Mock()
    app.export_path_var.get.return_value = r"C:\data\result.xlsx"
    with mock.patch.object(export_gui.os, "startfile") as startfile:
        app._open_export_folder()
    startfile.assert_called_once_with(r"C:\data")
```

**Step 2: Run test to verify it fails**

Run the same unittest command and confirm the new test fails because the method does not exist.

**Step 3: Write minimal implementation**

Add `_open_export_folder()` to `ExportApp`, use the directory of the latest export if present, else `EXPORT_DIR`, ensure the directory exists, and call `os.startfile()` on Windows.

**Step 4: Run test to verify it passes**

Run the unittest command again and confirm the folder-opening tests pass.

### Task 3: Add failing tests for optional phase-colored plotting

**Files:**
- Modify: `python/tests/test_export_gui_connection.py`
- Modify: `python/Export_gui.py`

**Step 1: Write the failing test**

Add tests that exercise `_update_ui()` with mocked axes/canvas and a `show_phase_colors_var` toggle:

```python
def test_update_ui_draws_colored_phase_markers_when_toggle_enabled():
    ...
    app.show_phase_colors_var.get.return_value = True
    export_gui.plot_queue.extend([(0.0, 0.2, "前进"), (0.1, 0.3, "屏住呼吸")])
    app._update_ui()
    app.phase_scatter.set_offsets.assert_called()
```

**Step 2: Run test to verify it fails**

Run the unittest command and confirm `_update_ui()` does not yet handle phase markers.

**Step 3: Write minimal implementation**

Store state-tagged plot points in `plot_queue`, add a checkbox in the GUI, create a scatter artist during plot setup, and update `_update_ui()` so the markers appear only when the toggle is enabled.

**Step 4: Run test to verify it passes**

Run the unittest command and confirm the plotting tests pass.

### Task 4: Verify end-to-end behavior and rebuild

**Files:**
- Modify: `python/Export_gui.spec` only if packaging inputs change
- Output: `python/dist/Export_gui.exe`

**Step 1: Run the focused test suite**

Run: `python -m unittest C:\Users\ROG\Desktop\Godirect\python\tests\test_export_gui_connection.py`
Expected: all tests pass.

**Step 2: Run syntax verification**

Run: `python -m py_compile C:\Users\ROG\Desktop\Godirect\python\Export_gui.py`
Expected: exit code 0.

**Step 3: Rebuild the executable**

Run: `pyinstaller --clean --noconfirm Export_gui.spec`
Expected: build succeeds and updates `python/dist/Export_gui.exe`.

**Step 4: Smoke test**

Run the rebuilt exe briefly and verify the process stays alive long enough to start.
