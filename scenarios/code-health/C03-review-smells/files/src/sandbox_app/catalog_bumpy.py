"""One smell: a bumpy road (two separate nested blocks in one function)."""


def split_rows(rows: list[dict[str, int]]) -> tuple[list[int], list[int]]:
    """Positive amounts and negative amounts from the rows."""
    credits: list[int] = []
    debits: list[int] = []
    for row in rows:
        if row["amount"] > 0:
            credits.append(row["amount"])
    for row in rows:
        if row["amount"] < 0:
            debits.append(row["amount"])
    return credits, debits
