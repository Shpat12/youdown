"""Entry point used for development and by PyInstaller."""
import multiprocessing

from youdown.main import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
