"""Rend le TEI conforme au schema tei_all, sans changer ni deplacer un caractere du texte."""
from __future__ import annotations

from lxml import etree as ET

from ladas2tei.constantes import qname


# Texte d'une <div> ; <signed> et <dateline> ne sont permis qu'en fin de <div> (dateline : aussi au debut).
CONTENT_TAGS = {"p", "ab", "lg", "l", "list", "quote", "head", "sp"}
CLOSING_TAGS = {"signed", "dateline"}
# Elements poses juste avant un texte : ils partent avec lui dans la nouvelle <div>.
LEADING_TAGS = {"pb", "milestone", "fw", "note"}


def make_valid(root: ET._Element) -> int:
    """Corrige sur place ce que la conversion ecrit hors du schema.

    Sans effet sur un TEI deja conforme, et la seconde fois.

    :param root: element <TEI>, ou tout element qui contient des <div>.
    :type root: ET._Element

    :return: Nombre de <div> ouvertes.
    :rtype: int
    """
    wrap_loose_stamps(root)
    return split_divs(root)


def wrap_loose_stamps(root: ET._Element) -> None:
    """Met dans <note type="stamp"> les tampons places entre deux paragraphes.

    TEI n'admet <stamp> que dans une phrase ; un tampon dans un paragraphe reste ou il est.

    :param root: element qui contient les tampons.
    :type root: ET._Element

    :return: None; l'arbre est modifie sur place.
    :rtype: None
    """
    for stamp in list(root.iter(qname("stamp"))):
        if tag_name(stamp.getparent()) in {"div", "body"}:
            note = ET.Element(qname("note"), type="stamp")
            note.tail, stamp.tail = stamp.tail, None
            stamp.addprevious(note)
            note.append(stamp)


def split_divs(root: ET._Element) -> int:
    """Ouvre une <div> pour le texte qui n'a plus le droit d'etre dans la sienne.

    Deux cas : apres une signature ou une date de fin (« Et seelle du grand seau »,
    un enregistrement, une autre piece), et apres une <div> emboitee.

    :param root: element qui contient les <div>.
    :type root: ET._Element

    :return: Nombre de <div> ouvertes.
    :rtype: int
    """
    opened = 0
    queue = list(root.iter(qname("div")))
    while queue:
        div = queue.pop(0)
        has_text = closed = False
        for index, element in enumerate(div):
            name = tag_name(element)
            if name == "div":  # apres une <div> emboitee, seulement des <div>
                if any(tag_name(sibling) in CONTENT_TAGS | CLOSING_TAGS for sibling in list(div)[index + 1:]):
                    new_div = ET.Element(qname("div"))
                    div[index].addnext(new_div)
                    new_div.extend(list(div)[index + 2:])
                    queue.append(new_div)
                    opened += 1
                break
            if name in CLOSING_TAGS and (has_text or name == "signed"):
                closed = True
            elif name in CONTENT_TAGS:
                if closed:
                    start = index
                    while start and tag_name(div[start - 1]) in LEADING_TAGS:
                        start -= 1
                    move_to_new_div(div, start)
                    queue.insert(0, div.getnext())
                    opened += 1
                    break
                has_text = has_text or name != "head"  # une date juste apres le titre est en tete, pas a la fin
    return opened


def move_to_new_div(div: ET._Element, start: int) -> None:
    """Deplace la fin d'une <div> dans une <div> neuve, placee juste apres.

    :param div: division a couper.
    :type div: ET._Element
    :param start: rang du premier enfant a deplacer.
    :type start: int

    :return: None; l'arbre est modifie sur place.
    :rtype: None
    """
    rest = list(div)[start:]
    new_div = ET.Element(qname("div"))
    new_div.tail, div.tail = div.tail, None
    div.addnext(new_div)
    new_div.extend(rest)


def tag_name(element: ET._Element | None) -> str:
    """Donne le nom d'un element sans son espace de noms.

    :param element: element, commentaire, instruction ou None.
    :type element: ET._Element | None

    :return: Nom local, vide pour un commentaire, une instruction ou None.
    :rtype: str
    """
    return ET.QName(element).localname if element is not None and isinstance(element.tag, str) else ""
