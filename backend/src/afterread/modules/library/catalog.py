import re


def isbn_query(query: str) -> str:
    return re.sub(r"[-\s]", "", query)


EDITION_SEARCH = """
    SELECT b.id AS catalog_book_id, e.id AS edition_id, b.title, b.authors,
           e.isbn13, e.publisher, e.published_year AS year
    FROM catalog_books b JOIN editions e ON e.book_id=b.id
    WHERE (strpos(lower(b.title), lower(%s)) > 0
        OR EXISTS (SELECT FROM jsonb_array_elements_text(b.authors) AS a(name)
                   WHERE strpos(lower(a.name), lower(%s)) > 0)
        OR e.isbn13 = %s)
"""
