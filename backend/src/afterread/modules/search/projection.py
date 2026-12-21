import re
import unicodedata


def can_switch(
    watermark: int, sequence: int, scope_valid: bool, verified: bool
) -> bool:
    return watermark == sequence and scope_valid and verified


def tokens(text, *, query=False):
    """Chinese bigrams preserve words within an unsegmented sentence."""
    words = []
    for word in re.findall(
        r"[一-鿿]+|[a-z0-9]+", unicodedata.normalize("NFKC", text).lower()
    ):
        if "一" <= word[0] <= "鿿":
            if not query or len(word) == 1:
                words.extend(word)
            words.extend(word[i : i + 2] for i in range(len(word) - 1))
        else:
            words.append(word)
    return " ".join(words)
