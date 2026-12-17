"""Punto de entrada de la GUI para PyInstaller.

src/main.py usa imports relativos, así que no puede ejecutarse como script suelto.
"""

from src.main import main

if __name__ == "__main__":
    main()
