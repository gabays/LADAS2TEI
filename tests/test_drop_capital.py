from lxml import etree as ET

from ladas2tei.tei import build_tei

TEI = "{http://www.tei-c.org/ns/1.0}"

ALTO = """<?xml version="1.0" encoding="UTF-8"?>
<alto xmlns="http://www.loc.gov/standards/alto/ns-v4#">
  <Description><MeasurementUnit>pixel</MeasurementUnit>
    <sourceImageInformation><fileName>p.png</fileName></sourceImageInformation></Description>
  <Tags>
    <OtherTag ID="BT1" LABEL="MainZone-Continued"/><OtherTag ID="BT2" LABEL="MainZone-DropCapital"/>
    <OtherTag ID="BT3" LABEL="MainZone-P"/><OtherTag ID="LT1" LABEL="DefaultLine"/>
  </Tags>
  <Layout><Page WIDTH="1000" HEIGHT="1500"><PrintSpace>
    <TextBlock ID="b1" TAGREFS="BT1" HPOS="60" VPOS="80" WIDTH="900" HEIGHT="400">
      <TextLine ID="l1" TAGREFS="LT1"><String CONTENT="Ous auez veu par ce diſcours"/></TextLine>
      <TextLine ID="l2" TAGREFS="LT1"><String CONTENT="ce qui c’eſt paſſé."/></TextLine>
    </TextBlock>
    <TextBlock ID="b2" TAGREFS="BT2" HPOS="70" VPOS="78" WIDTH="80" HEIGHT="90">
      <TextLine ID="l3" TAGREFS="LT1"><String CONTENT="V"/></TextLine>
    </TextBlock>
    <TextBlock ID="b3" TAGREFS="BT3" HPOS="60" VPOS="600" WIDTH="900" HEIGHT="300">
      <TextLine ID="l4" TAGREFS="LT1"><String CONTENT="Les fautes du Roy."/></TextLine>
    </TextBlock>
  </PrintSpace></Page></Layout>
</alto>"""


def test_drop_capital_opens_following_paragraph(tmp_path):
    path = tmp_path / "page_001.xml"
    path.write_text(ALTO, encoding="utf-8")
    body = build_tei([path]).getroot().find(f".//{TEI}body")

    paragraphs = list(body.iter(f"{TEI}p"))
    first = paragraphs[0]
    hi = first.find(f"{TEI}hi")
    # la lettrine est dans le paragraphe qu'elle introduit, juste après le premier <lb/>
    assert hi is not None and hi.get("rend") == "drop-capital" and hi.text == "V"
    assert ET.QName(hi.getprevious()).localname == "lb"
    assert hi.tail.startswith("Ous auez")
    # aucune lettrine isolée hors des paragraphes
    assert all(h.getparent().tag == f"{TEI}p" for h in body.iter(f"{TEI}hi"))
    # la zone "Continued" introduite par une lettrine devient un paragraphe à part entière
    assert first.get("rend") is None and len(paragraphs) == 2


def test_drop_capital_ignores_article_number_in_right_margin(tmp_path):
    # Ordonnance de 1570 (Plantin) : le numero d'article, dans la marge de droite, attirait la lettrine du paragraphe.
    margin = """<TextBlock ID="b4" TAGREFS="BT4" HPOS="965" VPOS="79" WIDTH="30" HEIGHT="20">
      <TextLine ID="l5" TAGREFS="LT1"><String CONTENT="XVI."/></TextLine>
    </TextBlock>
  </PrintSpace>"""
    tag = '<OtherTag ID="BT4" LABEL="MarginTextZone-P"/><OtherTag ID="LT1"'
    path = tmp_path / "page_001.xml"
    path.write_text(ALTO.replace("</PrintSpace>", margin).replace('<OtherTag ID="LT1"', tag), encoding="utf-8")
    body = build_tei([path]).getroot().find(f".//{TEI}body")

    hi = body.find(f".//{TEI}hi")
    assert hi.getparent().tag == f"{TEI}p" and hi.tail.startswith("Ous auez")
