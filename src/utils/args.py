"""División de líneas de argumentos respetando comillas y rutas con espacios."""

import os
import shlex
from typing import List, Optional


def split_args(text: Optional[str]) -> List[str]:
    """Como shlex.split, pero conserva las barras invertidas de las rutas en Windows."""
    if not text:
        return []
    try:
        if os.name != "nt":
            return shlex.split(text)
        lexer = shlex.shlex(text, posix=True, punctuation_chars=False)
        lexer.whitespace_split = True
        lexer.commenters = ""
        lexer.escape = ""
        return list(lexer)
    except ValueError as e:
        raise ValueError(f"Comillas sin cerrar en: {text}") from e
