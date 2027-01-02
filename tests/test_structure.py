from lxml import etree as ET

from ladas2tei.models import TeiConversion
from ladas2tei.tei import build_tei

TEI = "{http://www.tei-c.org/ns/1.0}"
TAGS = """<Tags><OtherTag ID="BT1" LABEL="MainZone-P"/><OtherTag ID="BT2" LABEL="MainZone-Continued"/>
<OtherTag ID="BT3" LABEL="MainZone-Lg"/><OtherTag ID="BT4" LABEL="MainZone-Head"/>
<OtherTag ID="BT5" LABEL="TitlePageZone"/><OtherTag ID="BT6" LABEL="NumberingZone"/>
<OtherTag ID="BT7" LABEL="DigitizationArtefactZone"/><OtherTag ID="BT8" LABEL="QuireMarksZone"/><OtherTag ID="BT9" LABEL="RunningTitleZone"/><OtherTag ID="BT10" LABEL="StampZone"/><OtherTag ID="BT11" LABEL="MarginTextZone-ManuscriptAddendum"/><OtherTag ID="BT12" LABEL="MarginTextZone-P"/><OtherTag ID="BT13" LABEL="MainZone-Item"/><OtherTag ID="BT14" LABEL="GraphicZone"/><OtherTag ID="BT15" LABEL="GraphicZone-Head"/><OtherTag ID="LT1" LABEL="DefaultLine"/></Tags>"""


def page(blocks: str) -> str:
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<alto xmlns="http://www.loc.gov/standards/alto/ns-v4#"><Description><MeasurementUnit>pixel</MeasurementUnit>
<sourceImageInformation><fileName>p.png</fileName></sourceImageInformation></Description>{TAGS}
<Layout><Page WIDTH="1000" HEIGHT="1500"><PrintSpace>{blocks}</PrintSpace></Page></Layout></alto>"""


def block(tag: str, vpos: int, *lines: str) -> str:
    content = "".join(f'<TextLine TAGREFS="LT1"><String CONTENT="{l}"/></TextLine>' for l in lines)
    return f'<TextBlock TAGREFS="{tag}" HPOS="60" VPOS="{vpos}" WIDTH="900" HEIGHT="200">{content}</TextBlock>'


def convert(tmp_path, *pages):
    files = []
    for i, content in enumerate(pages, 1):
        f = tmp_path / f"p_{i:03d}.xml"
        f.write_text(page(content), encoding="utf-8")
        files.append(f)
    return build_tei(files).getroot().find(f".//{TEI}body")


def test_verse_lines_become_l(tmp_path):
    body = convert(tmp_path, block("BT3", 300, "LE ciel qui veut", "Que DE VALOYS"))
    lg = body.find(f".//{TEI}lg")
    assert [ET.QName(c).localname for c in lg] == ["l", "l"]
    assert "".join(lg[1].itertext()) == "Que DE VALOYS"


def test_turned_over_verse_stays_in_its_l(tmp_path):
    body = convert(tmp_path, block("BT3", 300, "En fin c est a ce coup qu il faut", "trousser bagage,",
                                   "Qui m a fait perdre en vain la plus belle saison", "Et meurtriers de mon corps, et mes pieds dif¬",
                                   "famans.", "et toute la ville de Blois qui s y trouve"))
    lg = body.find(f".//{TEI}lg")
    assert ["".join(v.itertext()) for v in lg][0].startswith("En fin") and len(lg[0]) == 2
    assert len(lg[2]) == 2  # mot coupe : la fin du mot reste dans le vers
    assert len(lg) == 4  # un vers entier sans capitale (OCR) reste un vers


def test_short_verse_alternating_keeps_its_l(tmp_path):
    # strophe a vers longs et courts alternes (bsb00075098) : chaque vers court est un vers
    body = convert(tmp_path, block("BT3", 300, "SVR la riue du Clain, en vne part", "qu il baigne",
                                   "Des flotz moins frequentez, verdoye", "vne campaigne"))
    assert len(body.find(f".//{TEI}lg")) == 4


def test_page_break_inside_continued_paragraph(tmp_path):
    body = convert(tmp_path, block("BT1", 300, "Le texte com¬"), block("BT2", 300, "mence ici."))
    p = body.find(f".//{TEI}p")
    pbs = list(body.iter(f"{TEI}pb"))
    assert len(pbs) == 2
    # le second saut de page est dans le paragraphe, entre les deux lignes
    assert pbs[1].getparent() is p
    assert pbs[1].getprevious().tail == "Le texte com¬"


def test_page_break_follows_current_division(tmp_path):
    body = convert(tmp_path,
                   block("BT1", 300, "Premier texte."),
                   block("BT4", 300, "TITRE") + block("BT1", 600, "Second texte."))
    divs = body.findall(f"{TEI}div")
    assert len(divs) == 2
    # le saut de page de la page 2 ouvre la nouvelle division, avant son titre
    assert ET.QName(divs[1][0]).localname == "pb" and ET.QName(divs[1][1]).localname == "head"


def test_head_after_title_page_opens_division(tmp_path):
    body = convert(tmp_path, block("BT5", 300, "LE FAUX VISAGE"), block("BT4", 300, "Anagramme"))
    divs = body.findall(f"{TEI}div")
    assert len(divs) == 2
    title_page = divs[0].find(f"{TEI}div[@type='titlePage']")
    # le texte de la page de titre est dans un <ab>, pas directement dans le <div>
    assert (title_page.text or "").strip() == "" and title_page.find(f"{TEI}ab") is not None
    assert divs[1].find(f"{TEI}head") is not None


def orphan_lines(vpos: int, *lines: str) -> str:
    """Lignes hors zone, comme dans le bloc factice d'eScriptorium (sans TAGREFS)."""
    content = "".join(
        f'<TextLine TAGREFS="LT1" HPOS="80" VPOS="{vpos + 40 * i}" WIDTH="800" HEIGHT="35">'
        f'<String CONTENT="{l}"/></TextLine>'
        for i, l in enumerate(lines)
    )
    return f'<TextBlock ID="eSc_dummyblock_">{content}</TextBlock>'


def test_lines_outside_any_zone_are_kept(tmp_path):
    # page sans aucune zone : le texte ne doit pas disparaitre
    body = convert(tmp_path, block("BT1", 100, "premiere page"), orphan_lines(100, "derniere ligne", "FIN."))
    text = "".join(body.itertext())
    assert "derniere ligne" in text and "FIN." in text
    pbs = body.findall(f".//{TEI}pb")
    assert len(pbs) == 2


def test_short_orphan_lines_are_noise(tmp_path):
    body = convert(tmp_path, block("BT1", 100, "texte") + orphan_lines(900, "¬", "2"))
    text = "".join(body.itertext())
    assert "¬" not in text and "2" not in text


def test_page_number_after_verses_keeps_page_order(tmp_path):
    # page 1 : paragraphe ; pages 2 et 3 : vers ; page 3 commence par son numéro
    body = convert(tmp_path,
                   block("BT1", 300, "Prose."),
                   block("BT3", 300, "Premier vers,"),
                   block("BT6", 100, "3") + block("BT3", 300, "Second vers."))
    pbs = list(body.iter(f"{TEI}pb"))
    assert len(pbs) == 3
    # le saut de la page 3 ne remonte pas dans le paragraphe de la page 1
    p = body.find(f".//{TEI}p")
    assert not any(ET.QName(c).localname == "pb" for c in p)
    order = [ET.QName(e).localname if ET.QName(e).localname != "l" else "".join(e.itertext())
             for e in body.iter(f"{TEI}pb", f"{TEI}l")]
    assert order == ["pb", "pb", "Premier vers,", "pb", "Second vers."]


def test_artefact_stays_on_its_page(tmp_path):
    body = convert(tmp_path, block("BT1", 300, "Prose."), block("BT3", 300, "Vers.") + block("BT7", 900, "Tampon"))
    fw = body.find(f".//{TEI}fw")
    assert fw.get("type") == "digitisation-artefact"
    assert fw.getparent().tag != f"{TEI}p"  # pas dans le paragraphe de la page 1


def test_other_numbering_before_continued_text(tmp_path):
    # la page 2 porte une mention qui n'est pas un numéro de page, puis la suite du paragraphe
    body = convert(tmp_path, block("BT1", 300, "Le texte com¬"), block("BT6", 100, "7C.") + block("BT2", 300, "mence ici."))
    p = body.find(f".//{TEI}p")
    pbs = list(body.iter(f"{TEI}pb"))
    assert pbs[1].getparent() is p  # le saut de page est dans le paragraphe, avant sa suite
    assert "".join(p.itertext()).endswith("mence ici.")


def test_quire_mark_does_not_break_paragraph(tmp_path):
    # une signature de cahier en bas de page ne coupe pas le paragraphe qui continue sur la page suivante
    body = convert(tmp_path, block("BT1", 300, "Le texte com¬") + block("BT8", 1400, "A ij"),
                   block("BT6", 100, "2") + block("BT2", 300, "mence ici."))
    p = body.find(f".//{TEI}p")
    pbs = list(body.iter(f"{TEI}pb"))
    assert pbs[1].getparent() is p
    assert "".join(p.itertext()).endswith("mence ici.")


def test_page_without_text_keeps_order(tmp_path):
    body = convert(tmp_path, block("BT1", 300, "Prose."), "", block("BT6", 100, "3") + block("BT1", 300, "Suite."))
    pbs = [e for e in body.iter(f"{TEI}pb")]
    assert len(pbs) == 3
    order = [ET.QName(e).localname for e in body.iter(f"{TEI}pb", f"{TEI}p")]
    # p(page 1) … pb 2 … pb 3 dans l'ordre du document
    positions = {id(e): i for i, e in enumerate(body.iter())}
    assert positions[id(pbs[1])] < positions[id(pbs[2])]


def test_running_title_before_continued_text(tmp_path):
    body = convert(tmp_path, block("BT1", 300, "Le texte com¬"), block("BT9", 100, "HISTOIRE") + block("BT2", 300, "mence ici."))
    p = body.find(f".//{TEI}p")
    pbs = list(body.iter(f"{TEI}pb"))
    assert pbs[1].getparent() is p
    assert "".join(p.itertext()).endswith("mence ici.")


def test_stamp_does_not_break_continued_paragraph(tmp_path):
    # Brief discours, p. 2 : un tampon au bas de la page ne coupe pas le paragraphe qui continue
    body = convert(tmp_path,
                   block("BT1", 300, "pour autre") + block("BT10", 1300, "6"),
                   block("BT2", 100, "païs que pour Irlande."))
    ps = list(body.iter(f"{TEI}p"))
    assert len(ps) == 1
    p = ps[0]
    assert [ET.QName(c).localname for c in p if ET.QName(c).localname != "lb"] == ["stamp", "pb"]
    assert body.find(f".//{TEI}ab") is None


def test_manuscript_addendum_outside_title_page(tmp_path):
    # Brief discours, p. 1 : une note manuscrite n'est pas dans la page de titre
    body = convert(tmp_path, block("BT11", 50, "Kn. 399.") + block("BT5", 300, "BRIEF DISCOVRS", "A LONDRES."))
    tp = body.find(f".//{TEI}div[@type='titlePage']")
    assert tp is not None and tp.find(f".//{TEI}note") is None
    assert body.find(f".//{TEI}note[@type='handwritten']") is not None


def test_signatures_a_droite_ne_sont_pas_une_colonne():
    # Paragraphes pleine largeur et signatures en retrait a droite : une seule colonne, ordre de haut en bas
    from ladas2tei.models import AltoBlock
    from ladas2tei.ordering import detect_reading_columns, order_by_coordinates

    def bloc(i, label, h, v, w):
        return AltoBlock(label=label, lines=(i,), block_id=i, hpos=h, vpos=v, width=w, height=100)

    blocs = [bloc("fait", "MainZone-P", 49, 232, 1507), bloc("charles", "MainZone-Signed", 830, 470, 711),
             bloc("dessoubs", "MainZone-P", 166, 605, 591), bloc("bourdin", "MainZone-Signed", 949, 611, 590),
             bloc("lue", "MainZone-P", 28, 819, 1513), bloc("signe", "MainZone-Signed", 598, 1551, 936),
             bloc("auquel", "MainZone-P", 10, 2006, 1506)]
    assert detect_reading_columns(blocs) == []
    assert [b.block_id for b in order_by_coordinates(blocs)] == ["fait", "charles", "dessoubs", "bourdin", "lue", "signe", "auquel"]


def test_petits_titres_cales_a_droite_ne_sont_pas_une_colonne():
    # Sacre et coronnement, p. 14 : « Oraison. » en fin de derniere ligne, au-dessus de la priere qu'il annonce
    from ladas2tei.models import AltoBlock
    from ladas2tei.ordering import order_by_coordinates

    def bloc(i, label, h, v, w, haut):
        return AltoBlock(label=label, lines=(i,), block_id=i, hpos=h, vpos=v, width=w, height=haut)

    blocs = [bloc("suite", "MainZone-Continued", 259, 182, 901, 146), bloc("apres", "MainZone-P", 247, 329, 918, 574),
             bloc("seigneur", "MainZone-P", 250, 911, 904, 385), bloc("chantee", "MainZone-P", 242, 1295, 912, 238),
             bloc("dieu", "MainZone-P", 246, 1537, 903, 193), bloc("oraison1", "MainZone-Head", 1026, 860, 125, 50),
             bloc("oraison2", "MainZone-Head", 1021, 1489, 125, 44)]
    assert [b.block_id for b in order_by_coordinates(blocs)] == ["suite", "apres", "oraison1", "seigneur", "chantee", "oraison2", "dieu"]


def test_note_manuscrite_en_tete_ne_coupe_pas_le_paragraphe(tmp_path):
    # Lettres patentes de 1591, p. 5 : le folio manuscrit « 338 » au-dessus de la suite du paragraphe
    body = convert(tmp_path, block("BT1", 300, "ville de Char¬") + block("BT8", 1400, "A ij"),
                   block("BT11", 50, "338") + block("BT2", 300, "tres, en icelle"))
    p = body.find(f".//{TEI}p")
    assert body.find(f".//{TEI}ab") is None
    assert [ET.QName(c).localname for c in p if ET.QName(c).localname != "lb"] == ["fw", "pb", "note"]  # la signature reste sur la page 1
    assert p[-1].tail == "tres, en icelle"


def test_note_manuscrite_en_tete_avant_un_nouveau_paragraphe(tmp_path):
    body = convert(tmp_path, block("BT1", 300, "Fin."), block("BT11", 50, "339") + block("BT4", 300, "TITRE"))
    note = body.find(f".//{TEI}note")
    assert ET.QName(note.getparent()).localname == "div"
    assert ET.QName(note.getprevious()).localname == "pb"


def test_note_manuscrite_en_bas_de_page_reste_sur_sa_page(tmp_path):
    body = convert(tmp_path, block("BT1", 300, "Le texte com¬") + block("BT11", 1400, "cote"),
                   block("BT2", 300, "mence ici."))
    p = body.find(f".//{TEI}p")
    assert [ET.QName(c).localname for c in p if ET.QName(c).localname != "lb"] == ["note", "pb"]
    assert p[-1].tail == "mence ici."


def test_note_et_tampon_au_verso_de_la_page_de_titre(tmp_path):
    # Arrest de la Cour (1589), p. 2 : cote manuscrite et tampon au verso ; le titre reste sur la page 1
    body = convert(tmp_path, block("BT5", 300, "ARREST DE"),
                   block("BT11", 200, "Case") + block("BT10", 600, "LIBRARY"))
    tp = body.find(f".//{TEI}div[@type='titlePage']")
    assert tp.find(f".//{TEI}stamp") is None and tp.find(f".//{TEI}note") is None
    assert len(list(tp.iter(f"{TEI}pb"))) <= 1
    ordre = [ET.QName(e).localname for e in body.iter(f"{TEI}pb", f"{TEI}ab", f"{TEI}note", f"{TEI}stamp")]
    assert ordre == ["pb", "ab", "pb", "note", "note", "stamp"]  # le tampon est dans sa propre note (validity.py)


def test_tampon_en_tete_de_page_suit_le_saut_de_page(tmp_path):
    body = convert(tmp_path, block("BT1", 300, "Le texte com¬"), block("BT10", 50, "LIB") + block("BT2", 300, "mence."))
    p = body.find(f".//{TEI}p")
    assert [ET.QName(c).localname for c in p if ET.QName(c).localname != "lb"] == ["pb", "stamp"]


def test_signature_reste_sur_sa_page(tmp_path):
    # Arrêt de Poitiers, p. 3 : « A ij », au bas d'un paragraphe qui continue, arrivait page 6, après la fin du paragraphe
    body = convert(tmp_path, block("BT1", 300, "les Commu¬") + block("BT8", 1400, "A ij"), block("BT2", 100, "naultez et autres."))
    ordre = [ET.QName(e).localname for e in body.iter(f"{TEI}pb", f"{TEI}fw")]
    assert ordre == ["pb", "fw", "pb"]
    assert len(list(body.iter(f"{TEI}p"))) == 1


def noms(e):
    return [ET.QName(c).localname for c in e if ET.QName(c).localname != "lb"]


def test_note_de_marge_au_milieu_d_un_paragraphe(tmp_path):
    # Declaratio du roi de Navarre (bsb10157909) : une manchette entre deux pages d'un meme paragraphe avalait
    # la suite du texte ; elle reste a sa place, sur sa page, et le paragraphe continue
    body = convert(tmp_path,
                   block("BT1", 300, "dignitatem, for¬") + block("BT12", 600, "Vide 10."),
                   block("BT9", 50, "S. REGIS NAVARRAE.") + block("BT12", 100, "Augusti eod.") + block("BT2", 300, "tunasque"))
    ps = [p for p in body.iter(f"{TEI}p") if p.getparent().tag != f"{TEI}note"]
    assert len(ps) == 1 and noms(ps[0]) == ["note", "pb", "fw", "note"]
    assert ["".join(n.itertext()) for n in ps[0].iter(f"{TEI}note")] == ["Vide 10.", "Augusti eod."]
    assert "".join(ps[0].itertext()).startswith("dignitatem, for¬Vide") and "".join(ps[0].itertext()).endswith("tunasque")


def test_note_de_marge_a_la_fin_d_un_paragraphe(tmp_path):
    # le paragraphe suivant est un autre paragraphe : la note reste entre les deux, avant le saut de page
    body = convert(tmp_path,
                   block("BT1", 300, "Fin.") + block("BT12", 600, "Ibid."),
                   block("BT9", 50, "HISTOIRE") + block("BT6", 60, "2") + block("BT1", 300, "Autre."))
    div = next(p for p in body.iter(f"{TEI}p")).getparent()
    assert noms(div) == ["pb", "p", "note", "pb", "milestone", "fw", "p"]


def test_article_de_liste_sur_plusieurs_lignes(tmp_path):
    # Arrest translaté (arresttranslated00fran), p. 6 : seule la premiere ligne entrait dans l'<item>, la suite
    # tombait dans la <list>, hors de tout article (54 lignes perdues pour la normalisation)
    body = convert(tmp_path, block("BT13", 300, "Pour charge d huile cinq deniers, et la tierce", "partie d vn denier,")
                   + block("BT13", 600, "Pour cent de figues."))
    lst = body.find(f".//{TEI}list")
    assert [["".join(i.itertext()), len(i.findall(f"{TEI}lb"))] for i in lst] == [
        ["Pour charge d huile cinq deniers, et la tiercepartie d vn denier,", 2], ["Pour cent de figues.", 1]]
    assert not any((i.tail or "").strip() for i in lst) and not (lst.text or "").strip()


def test_numerotation_sur_deux_lignes(tmp_path):
    # meme cause : la deuxieme ligne sortait du <fw> et entrait dans le paragraphe
    body = convert(tmp_path, block("BT1", 300, "Le com¬"), block("BT6", 50, "Feuillet", "premier") + block("BT2", 300, "mun."))
    fw = body.find(f".//{TEI}fw[@type='numbering']")
    assert fw.text == "Feuillet premier" and not (fw.tail or "").strip()


def boite(tag: str, hpos: int, vpos: int, width: int, height: int, *lines: str) -> str:
    content = "".join(f'<TextLine TAGREFS="LT1"><String CONTENT="{l}"/></TextLine>' for l in lines)
    return f'<TextBlock TAGREFS="{tag}" HPOS="{hpos}" VPOS="{vpos}" WIDTH="{width}" HEIGHT="{height}">{content}</TextBlock>'


def test_legende_dans_sa_figure(tmp_path):
    # Figure et exposition des medailles, 1572 : « Endroict » et « Reuers », chacun au-dessus de sa medaille ;
    # la legende de gauche est plus basse que le cadre de droite
    body = convert(tmp_path, boite("BT15", 84, 680, 210, 63, "Endroict") + boite("BT14", 77, 675, 443, 557)
                   + boite("BT15", 629, 681, 196, 71, "Reuers") + boite("BT14", 524, 674, 462, 566)
                   + boite("BT4", 219, 505, 567, 145, "MEDAILLE") + boite("BT1", 54, 1245, 874, 230, "Le mercredy"))
    div = body.find(f"{TEI}div")
    assert [ET.QName(e).localname for e in div if ET.QName(e).localname != "pb"] == ["head", "figure", "figure", "p"]
    assert ["".join(f.itertext()).strip() for f in div.iter(f"{TEI}figure")] == ["Reuers", "Endroict"]
    assert all(ET.QName(f[0]).localname == "head" for f in div.iter(f"{TEI}figure"))


def test_la_legende_ne_change_rien_a_la_suite_du_texte(tmp_path):
    figure, suite = boite("BT14", 77, 100, 443, 557), block("BT2", 700, "mence ici.")
    noms = lambda body: [ET.QName(e).localname for e in body.find(f"{TEI}div")]  # noqa: E731
    sans = noms(convert(tmp_path, block("BT1", 200, "Le texte com¬"), figure + suite))
    avec = noms(convert(tmp_path, block("BT1", 200, "Le texte com¬"), figure + boite("BT15", 84, 110, 210, 63, "Reuers") + suite))
    assert avec == sans


def test_deux_zones_de_titre_font_deux_head(tmp_path):
    # Tumbeaux des Brise-Croix, p. 5 : le titre de la piece, un blanc, puis « SONNET. »
    body = convert(tmp_path, block("BT4", 100, "De Gaſpar de Colligni,", "Montcontour,") + block("BT4", 320, "SONNET.")
                   + block("BT3", 600, "L Admiral ſauoit bien"))
    div = body.find(f"{TEI}div")
    assert ["".join(h.itertext()) for h in div.findall(f"{TEI}head")] == ["De Gaſpar de Colligni,Montcontour,", "SONNET."]
    assert div.find(f"{TEI}lg") is not None and len(list(body.iter(f"{TEI}div"))) == 1


def test_mot_coupe_entre_deux_zones_de_titre(tmp_path):
    body = convert(tmp_path, block("BT4", 100, "DES CAVSES ET RAI¬") + block("BT4", 320, "SONS DE LA PRINSE"))
    assert len(list(body.iter(f"{TEI}head"))) == 1


def test_l_ordre_recu_est_garde_sur_demande(tmp_path):
    # feuillets relies dans le desordre : l'appelant donne les pages dans l'ordre du texte
    files = []
    for i in (1, 3, 2):
        f = tmp_path / f"p_{i}.xml"
        f.write_text(page(block("BT1", 100, f"page {i}")), encoding="utf-8")
        files.append(f)
    vues = lambda **o: [pb.get("facs")[-5] for pb in build_tei(files, TeiConversion(**o)).iter(f"{TEI}pb")]
    assert vues() == ["1", "2", "3"]
    assert vues(sort_pages=False) == ["1", "3", "2"]


def test_article_de_liste_coupe_par_la_page(tmp_path):
    # Litearchie (litearchiecontre00unse), p. 44-45 : « le hu¬ » restait dans l'<item>, « guenot » partait dans un <ab> a part,
    # et le mot entier etait introuvable
    body = convert(tmp_path, block("BT13", 300, "deux ennemis, le hu¬") + block("BT12", 310, "4") + block("BT8", 1400, "guenot,"),
                   block("BT9", 50, "LIVRE SECOND.") + block("BT2", 300, "guenot, et le factieux.") + block("BT13", 600, "Autre article."))
    items = list(body.iter(f"{TEI}item"))
    assert len(items) == 2 and body.find(f".//{TEI}ab") is None
    assert noms(items[0]) == ["note", "fw", "pb", "fw"] and "".join(items[0].itertext()).endswith("guenot, et le factieux.")


def test_pages_blanches_au_milieu_d_un_paragraphe(tmp_path):
    # Siege de Poitiers (bsb10178216), p. 83-86 : deux pages blanches entre « l'Abbeſ¬ » et « ſe »
    body = convert(tmp_path, block("BT1", 300, "du pré l Abbeſ¬") + block("BT8", 1400, "L 2"), "", "",
                   block("BT6", 50, "84") + block("BT2", 300, "ſe, pour tacher") + block("BT1", 700, "Ce iour"))
    ps = list(body.iter(f"{TEI}p"))
    assert len(ps) == 2 and noms(ps[0]) == ["fw", "pb", "pb", "pb", "milestone"]
    assert [pb.get("facs") for pb in body.iter(f"{TEI}pb")] == [f"p_{i:03d}.xml" for i in (1, 2, 3, 4)]


def test_image_au_milieu_d_un_paragraphe(tmp_path):
    # Histoire au vray du meurtre (histoireavvraydv00unse), p. 58-60 : une gravure en pleine page coupe la phrase
    body = convert(tmp_path, block("BT1", 300, "priſonnier du Roy, et"), block("BT14", 100) + block("BT15", 1300, "REPRESENTATION"),
                   block("BT2", 300, "que ſ il branſloit"))
    p = body.find(f".//{TEI}p")
    assert noms(p) == ["pb", "figure", "pb"] and "".join(p.itertext()).endswith("que ſ il branſloit")


def test_suite_apres_un_vers_reste_a_part(tmp_path):
    body = convert(tmp_path, block("BT3", 300, "Lucis labaſcat munere,"), block("BT2", 300, "dict le Poëte"))
    assert body.find(f".//{TEI}ab").get("rend") == "continued"


def test_mot_coupe_dans_un_vers_a_cote_d_une_lettrine(tmp_path):
    # Elegie du Puy (bsb10177869), p. 11 : « VILLE du Puy, de Lan¬ / guedoc seconde, » est un seul vers
    body = convert(tmp_path, block("BT3", 300, "ILLE du Puy, de Lan¬", "guedoc ſeconde,", "Tu te peux dire auoir heu ce bon heur,"))
    assert ["".join(v.itertext()) for v in body.iter(f"{TEI}l")] == ["ILLE du Puy, de Lan¬guedoc ſeconde,", "Tu te peux dire auoir heu ce bon heur,"]
