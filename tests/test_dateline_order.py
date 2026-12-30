from ladas2tei.models import AltoBlock, AltoPage
from ladas2tei.ordering import order_page


def page(*blocks):
    return AltoPage(source="p.xml", blocks=tuple(blocks))


def block(label, text, vpos):
    return AltoBlock(label=label, lines=(text,), hpos=150, vpos=vpos, width=700, height=60)


def test_dateline_stays_below_end_of_previous_text():
    """Fin d'une lettre commencee sur la page d'avant, puis sa date : la date ne remonte pas en tete de page."""
    blocks = order_page(page(
        block("MainZone-Dateline", "Du vingtquatrieſme iour", 240),
        block("MainZone-P", "Voyla comment", 400),
        block("MainZone-Continued", "uiendra trouuer", 179),
    )).blocks
    assert [b.label for b in blocks] == ["MainZone-Continued", "MainZone-Dateline", "MainZone-P"]


def test_dateline_at_top_of_page_stays_first():
    blocks = order_page(page(
        block("MainZone-P", "Voyla comment", 400),
        block("MainZone-Dateline", "Paris, le 3 mai", 100),
    )).blocks
    assert [b.label for b in blocks] == ["MainZone-Dateline", "MainZone-P"]
