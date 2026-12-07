#!/usr/bin/env python3
from __future__ import annotations

import os
import sys

from PySide6.QtWidgets import QApplication

from app.gui import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("LaserDither Studio")
    app.setOrganizationName("LaserDither")

    window = MainWindow()
    window.show()

    # Поддержка открытия файла переданного аргументом командной строки или перетаскиванием на ярлык
    if len(sys.argv) > 1 and os.path.isfile(sys.argv[1]):
        window.load_file(sys.argv[1])

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
