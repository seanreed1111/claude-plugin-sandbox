"""Order status labels."""


def status_label(code: int, rush: bool = False, region: str = "us") -> str:
    """Human label for a status code."""
    if code == 0:
        if rush:
            if region == "us":
                return "new (rush, us)"
            else:
                if region == "eu":
                    return "new (rush, eu)"
                else:
                    return "new (rush)"
        else:
            return "new"
    elif code == 1:
        if rush:
            if region == "us":
                return "paid (rush, us)"
            else:
                return "paid (rush)"
        else:
            return "paid"
    elif code == 2:
        if rush:
            return "shipped (rush)"
        else:
            if region == "eu":
                return "shipped (eu)"
            else:
                return "shipped"
    else:
        return "unknown"
