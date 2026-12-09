"""Small text helpers."""
import re
import unicodedata


def title_case(text):
    return " ".join(w[:1].upper() + w[1:] for w in text.split())


def slugify(text):
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")
