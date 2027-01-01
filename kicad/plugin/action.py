"""The toolbar button. Rendering only — no policy lives here.

KiCad 11 runs this file as its own process, in a virtual environment built from
requirements.txt, and answers questions over its IPC API. Everything that
touches KiCad or a window is in this file; staging, runner and summary touch
neither, which is what lets them be tested without KiCad.
"""
import os
import queue
import sys
import threading

import runner
import staging
import summary

PASSED = "prefab-gate: passed"
BLOCKED = "prefab-gate: blocked"
UNVERIFIED = "prefab-gate: unverified"


def _connect():
    """Imported here so the module loads, and can be tested, without kipy."""
    from kipy import KiCad
    return KiCad()


def board_path(document):
    """Full path of an open board, or "" when it was never saved."""
    if not document.board_filename:
        return ""
    return os.path.join(document.project.path, document.board_filename)


def check(connect=_connect):
    """Check the board open in KiCad; return (title, text) for the window."""
    try:
        kicad = connect()
        board = board_path(kicad.get_board().document)
        # Use the kicad-cli belonging to the KiCad that launched this, not
        # whichever one PATH finds first. An explicit choice still wins.
        if not os.environ.get("KICAD_CLI"):
            os.environ["KICAD_CLI"] = kicad.get_kicad_binary_path("kicad-cli")
        result = runner.run_check(board)
    except staging.StagingError as exc:
        return UNVERIFIED, str(exc)
    except Exception as exc:  # noqa: BLE001
        # A plugin that dies silently leaves the user believing the board
        # was checked. Anything unexpected is reported as "not verified".
        return UNVERIFIED, (
            "prefab-gate could not check this board, so it is unverified."
            f"\n\n{exc.__class__.__name__}: {exc}")

    text = summary.summarise(result, board)
    if result.verdict is None:
        return UNVERIFIED, text
    return (PASSED if result.verdict.get("passed") else BLOCKED), text


def _show(tk):
    """Open a window at once, and fill it in when the check finishes.

    DRC takes seconds, and this process does not block KiCad, so without a
    window the button would look as though it had done nothing.
    """
    root = tk.Tk()
    root.title("prefab-gate: checking")
    tk.Button(root, text="Close", command=root.destroy).pack(
        side="bottom", pady=8)
    scrollbar = tk.Scrollbar(root)
    scrollbar.pack(side="right", fill="y")
    body = tk.Text(root, width=90, height=24, wrap="word", padx=12, pady=12,
                   yscrollcommand=scrollbar.set)
    body.pack(side="left", fill="both", expand=True)
    scrollbar.config(command=body.yview)

    def write(text):
        body.config(state="normal")
        body.delete("1.0", "end")
        body.insert("1.0", text)
        body.config(state="disabled")

    # Tk may only be touched from this thread, so the worker hands its result
    # over through a queue.
    done = queue.Queue()
    threading.Thread(target=lambda: done.put(check()), daemon=True).start()

    def poll():
        try:
            title, text = done.get_nowait()
        except queue.Empty:
            root.after(100, poll)
            return
        root.title(title)
        write(text)

    write("Checking the board…")
    root.lift()
    root.focus_force()
    poll()
    root.mainloop()


def main():
    try:
        import tkinter
    except ImportError as exc:
        # KiCad shows a plugin's stderr in its status bar.
        title, text = check()
        print(f"{title}\n\n{text}\n\nNo window could be shown because this "
              f"Python has no tkinter ({exc}).", file=sys.stderr)
        return 1
    _show(tkinter)
    return 0


if __name__ == "__main__":
    sys.exit(main())
