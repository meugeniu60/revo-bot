"""Launch the Revo Studio desktop workspace."""

import tkinter as tk

from revo.ui.app import Studio


def main():
    root = tk.Tk()
    Studio(root)
    root.mainloop()


if __name__ == "__main__":
    main()
