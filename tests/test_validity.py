"""Conformite du TEI avec tei_all : rien n'est change ni deplace dans le texte."""
from lxml import etree as ET

from ladas2tei.models import TeiConversion
from ladas2tei.tei import build_header, build_tei
from ladas2tei.validity import make_valid

TEI = "{http://www.tei-c.org/ns/1.0}"
LABELS = ("MainZone-P", "MainZone-Lg", "MainZone-Head", "MainZone-Signed", "MainZone-PStyled", "DropCapitalZone", "StampZone")
TAGS = "".join(f'<OtherTag ID="{label}" LABEL="{label}"/>' for label in LABELS)


def names(element) -> list[str]:
    return [ET.QName(child).localname for child in element]


def body_of(xml: str):
    return ET.fromstring(f'<body xmlns="{TEI[1:-1]}">{xml}</body>')


def convert(tmp_path, *blocks, **options):
    content = "".join(
        f'<TextBlock TAGREFS="{label}" HPOS="{x}" VPOS="{y}" WIDTH="{w}" HEIGHT="{h}">'
        + "".join(f'<TextLine><String CONTENT="{line}"/></TextLine>' for line in lines) + "</TextBlock>"
        for label, (x, y, w, h), *lines in blocks)
    path = tmp_path / "p_001.xml"
    path.write_text(f'<alto xmlns="http://www.loc.gov/standards/alto/ns-v4#"><Tags>{TAGS}</Tags><Layout>'
                    f'<Page WIDTH="1000" HEIGHT="1500"><PrintSpace>{content}</PrintSpace></Page></Layout></alto>', encoding="utf-8")
    return build_tei([path], TeiConversion(title="t", **options)).getroot().find(f".//{TEI}body")


def test_text_after_a_signature_opens_a_div():
    body = body_of('<div><p>Donne a Paris.</p><signed>HENRY.</signed><pb n="3"/><p>Et seelle du grand seau.</p>'
                   '<signed>PINART.</signed><stamp>LIBRARY</stamp><p>Leu et publie.</p></div>')
    text = "".join(body.itertext())
    assert make_valid(body) == 2
    assert [names(div) for div in body] == [["p", "signed"], ["pb", "p", "signed"], ["note", "p"]]
    assert "".join(body.itertext()) == text
    assert make_valid(body) == 0  # sans effet la seconde fois


def test_text_after_a_nested_div_opens_a_div():
    body = body_of('<div><div type="titlePage"><ab>Edict du Roy</ab></div><pb n="2"/><ab>Henry par la grace</ab></div>')
    make_valid(body)
    assert names(body[0]) == ["div", "div"] and names(body[0][1]) == ["pb", "ab"]


def test_valid_div_is_unchanged():
    xml = "<div><head>T</head><dateline>Du 22. iour</dateline><p>Texte <stamp>B</stamp>.</p><signed>HENRY.</signed></div>"
    body = body_of(xml)
    assert make_valid(body) == 0 and ET.tostring(body) == ET.tostring(body_of(xml))


def test_loose_stamp_goes_in_a_note(tmp_path):
    body = convert(tmp_path, ("StampZone", (300, 100, 200, 100), "LIBRARY"), ("MainZone-P", (60, 400, 900, 200), "Texte."))
    assert body.find(f".//{TEI}note[@type='stamp']/{TEI}stamp") is not None
    assert not body.findall(f"{TEI}div/{TEI}stamp")


def test_theatre_drop_capital_goes_in_its_verse(tmp_path):
    # Britannicus (1670), acte IV, scene II : « A » restait a la fin de la page, loin de « Pprochez-vous »
    body = convert(tmp_path, ("MainZone-Head", (200, 300, 200, 40), "AGRIPPINE."),
                   ("DropCapitalZone", (60, 402, 70, 80), "A"),
                   ("MainZone-Lg", (60, 400, 900, 200), "Pprochez-vous, Neron", "On veut sur vos soupcons"), theatre=True)
    verse = body.find(f".//{TEI}sp/{TEI}lg/{TEI}l")
    assert "".join(verse.itertext()).strip() == "APprochez-vous, Neron" and verse.find(f"{TEI}hi") is not None
    assert not body.findall(f"{TEI}div/{TEI}hi")


def test_header_publication_statement():
    def statement(**metadata):
        return build_header("T", metadata).find(f".//{TEI}publicationStmt")

    assert names(statement()) == ["p"]
    assert names(statement(publisher="X", date="2020", publication="Y")) == ["publisher", "date", "availability"]
    assert names(statement(date="2020")) == ["p"]
    assert statement(date="vers 1580").find(f".//{TEI}date").get("when") is None
