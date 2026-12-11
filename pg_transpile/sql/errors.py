"""Errors raised while reading or converting SQL text."""


class TranspileError(ValueError):
    """A source construct is malformed or outside the supported subset."""

    def __init__(self, message: str, source: str, position: int) -> None:
        self.message = message
        self.source = source
        self.position = position
        excerpt = source[position : position + 24].splitlines()
        excerpt = excerpt[0] if excerpt else ""
        detail = f" próximo a {excerpt!r}" if excerpt else " no fim da entrada"
        super().__init__(f"{message} na posição {position}{detail}.")
