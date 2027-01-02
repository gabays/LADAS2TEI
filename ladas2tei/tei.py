from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Iterable, Sequence

from lxml import etree as ET

from ladas2tei.alto import parse_alto, sort_alto_files
from ladas2tei.constantes import NSMAP, TEI_NS, XML_NS, qname
from ladas2tei.mappings import CUMULATIVE_PARENT_LABELS, EMPTY_TEXT_CONTAINER_LABELS, LADAS_TO_TEI
from ladas2tei.models import AltoBlock, AltoPage, TeiConversion, TeiElementSpec
from ladas2tei.ordering import DROP_CAPITAL_LABELS, is_empty_ignored_block, order_page, order_theatre_page
from ladas2tei.validity import make_valid


def build_tei(
    alto_files: Sequence[str | Path],
    conversion: TeiConversion | None = None,
) -> ET._ElementTree:
    """Construit un document TEI complet depuis des fichiers ALTO.

    :param alto_files: chemins vers les fichiers ALTO a convertir.
    :type alto_files: Sequence[str | Path]
    :param conversion: options de conversion, ou None pour les options par defaut.
    :type conversion: TeiConversion | None

    :return: Arbre XML TEI complet.
    :rtype: ET._ElementTree
    """
    conversion = conversion or TeiConversion()
    pages = []

    # On lit et on ordonne chaque page avant de commencer a creer le TEI.
    for path in sort_alto_files(alto_files) if conversion.sort_pages else alto_files:
        parsed_page = parse_alto(path)
        ordered_page = order_theatre_page(parsed_page) if conversion.theatre else order_page(parsed_page)
        pages.append(ordered_page)
    title = conversion.title or document_title(pages)

    root = ET.Element(qname("TEI"), nsmap=NSMAP)
    root.append(build_header(title, conversion.metadata))
    text = ET.SubElement(root, qname("text"))
    body = ET.SubElement(text, qname("body"))
    div_parent = body
    if conversion.article:
        # Le mode article manuel enveloppe toute l'entree convertie.
        div_parent = ET.SubElement(body, qname("div"), type="article")
    current_div = ET.SubElement(div_parent, qname("div"))
    context = ConversionContext(
        body=body,
        div_parent=div_parent,
        current_div=current_div,
        theatre=conversion.theatre,
    )

    # Les pages sont ajoutees dans l'ordre, avec un pb avant leurs blocs.
    for page in pages:
        context.pending_pb = page_break(page)
        if context.theatre:
            context.flush_pb()
        for block in page.blocks:
            context.add_block(block)
        context.flush_drop_capital()
        context.flush_pb()

    join_continued(root)
    make_valid(root)
    return ET.ElementTree(root)


@dataclass
class ConversionContext:
    """Garde l'etat courant pendant la construction du corps TEI.

    :param body: element <body> du document TEI.
    :type body: ET._Element
    :param div_parent: parent direct des divisions de contenu.
    :type div_parent: ET._Element
    :param current_div: division TEI actuellement remplie.
    :type current_div: ET._Element
    :param last_by_label: dernier element cree pour chaque label LADaS.
    :type last_by_label: dict[str, ET._Element]
    :param open_note: note marginale ouverte, si elle existe.
    :type open_note: ET._Element | None
    :param open_list: liste ouverte, si elle existe.
    :type open_list: ET._Element | None
    :param last_text_element: dernier element textuel cree.
    :type last_text_element: ET._Element | None
    :param last_text_block: dernier bloc ALTO textuel traite.
    :type last_text_block: AltoBlock | None
    :param last_article: dernier div article connu.
    :type last_article: ET._Element | None
    :param open_speech: replique <sp> ouverte en mode theatre.
    :type open_speech: ET._Element | None
    :param column_breaks: colonnes deja signalees par milestone.
    :type column_breaks: set[int]
    :param graphic_part_targets: parties graphiques pouvant recevoir un titre.
    :type graphic_part_targets: list[ET._Element]
    :param theatre: active le traitement specifique des pieces de theatre.
    :type theatre: bool

    :return: Objet modifiable utilise pendant la conversion.
    :rtype: ConversionContext
    """

    body: ET._Element
    div_parent: ET._Element
    current_div: ET._Element
    last_by_label: dict[str, ET._Element] = field(default_factory=dict)
    open_note: ET._Element | None = None
    open_list: ET._Element | None = None
    last_text_element: ET._Element | None = None
    last_text_block: AltoBlock | None = None
    last_article: ET._Element | None = None
    open_speech: ET._Element | None = None
    column_breaks: set[int] = field(default_factory=set)
    graphic_part_targets: list[ET._Element] = field(default_factory=list)
    theatre: bool = False
    pending_drop_capital: AltoBlock | None = None
    pending_pb: ET._Element | None = None
    pending_notes: list[ET._Element] = field(default_factory=list)
    last_target: ET._Element | None = None
    margin_notes: list[ET._Element] = field(default_factory=list)

    def add_block(self, block: AltoBlock) -> None:
        """Ajoute un bloc ALTO dans le corps TEI.

        :param block: bloc ALTO ordonne a convertir.
        :type block: AltoBlock

        :return: None; modifie le contexte TEI courant.
        :rtype: None
        """
        # Le mode theatre intercepte certains labels avant le mapping normal.
        if self.theatre and self.add_theatre_block(block):
            return

        # Les numeros de page peuvent etre ajoutes dans le dernier paragraphe.
        if block.label == "NumberingZone":
            numbering = numbering_element(block)
            is_page_number = ET.QName(numbering).localname == "milestone"
            # Seulement si ce paragraphe est bien le dernier element ecrit : sinon (vers, signature...
            # venus apres lui) le <pb/> remonterait une ou plusieurs pages plus haut.
            # (numero de page ou autre mention, « 7C. » par ex. : le texte qui suit peut continuer ce paragraphe,
            # et un <pb/> pose dans la division le laisserait derriere la suite du texte)
            if self.margin_notes and self.pending_pb is not None:
                self.pending_notes.append(numbering)  # apres une note de marge : voir add_margin_note
            elif self.last_text_element is not None and self.last_text_element is self.last_target:
                self.place_pb(inside=self.last_text_element)
                self.last_text_element.append(numbering)
            else:
                self.flush_pb()
                self.current_div.append(numbering)
            self._reset_inline_containers()
            return

        if is_empty_ignored_block(block):
            return

        # Titre courant en tete de page alors que le paragraphe precedent continue : le saut de page et le
        # titre vont dans ce paragraphe (comme un numero de page), sinon la suite du texte les precederait.
        if (block.label == "RunningTitleZone" and self.pending_pb is not None
                and self.last_text_element is not None and self.last_text_element is self.last_target):
            spec = LADAS_TO_TEI[block.label]
            if self.margin_notes:  # apres une note de marge : voir add_margin_note
                running_title = ET.Element(qname(spec.path[0]), dict(spec.attrs))
                self.pending_notes.append(running_title)
            else:
                self.place_pb(inside=self.last_text_element)
                running_title = ET.SubElement(self.last_text_element, qname(spec.path[0]), dict(spec.attrs))
            add_lines(running_title, lines_for_output(block))
            self._reset_inline_containers()
            return

        # Note manuscrite (foliotation d'un possesseur...) en tete de page alors que le paragraphe precedent
        # continue peut-etre : gardee en attente, elle suivra le saut de page la ou il sera place.
        if (block.label == "MarginTextZone-ManuscriptAddendum" and self.pending_pb is not None
                and self.open_paragraph()):
            spec = LADAS_TO_TEI[block.label]
            note = ET.Element(qname(spec.path[0]), dict(spec.attrs))
            add_lines(note, lines_for_output(block))
            self.pending_notes.append(note)
            return

        if (block.label.startswith("MarginTextZone") and block.label != "MarginTextZone-ManuscriptAddendum"
                and self.open_paragraph()):
            self.add_margin_note(block)
            return

        # La lettrine est gardee en attente pour etre inseree dans le bloc de texte suivant.
        if block.label in DROP_CAPITAL_LABELS:
            self.flush_drop_capital()
            self.pending_drop_capital = block
            return

        # Une lettrine ouvre toujours un nouveau paragraphe, meme si la zone est etiquetee "Continued".
        starts_with_drop = self.pending_drop_capital is not None
        label = block.label
        if starts_with_drop and label.endswith("-Continued"):
            label = label.replace("-Continued", "-P")
        spec = LADAS_TO_TEI.get(label, TeiElementSpec(("ab",)))
        target = self.last_text_element
        lines = lines_for_output(block)

        # Si le bloc ne continue pas le precedent, on cree une nouvelle cible TEI.
        continuing = not (starts_with_drop or not self.should_continue_previous_text(block))
        if continuing and target is not None:
            target.extend(self.margin_notes)  # manchettes a cote de ce paragraphe : a leur place, avant la suite
            self.place_pb(inside=target)
        if not continuing:
            parent = self.parent_for(block, spec)
            if is_labelled_head_tail(block):
                target = self.target_for_labelled_head(parent, block, spec)
                lines = (block.lines[-1],)
            else:
                target = self.target_for(parent, block, spec)

        if not continuing:
            self.place_pb(before=target)
        self.add_column_milestone(block, target)
        n_before = len(target)
        # 1. un groupe de vers recoit un <l> par ligne
        if ET.QName(target).localname == "lg":
            add_verse_lines(target, lines)
        else:
            add_lines(target, lines)
        self.insert_drop_capital(target, n_before)
        self.remember_block(block, target)
        if ET.QName(target).localname not in {"fw", "figure", "milestone", "stamp"} \
                and block.label != "MarginTextZone-ManuscriptAddendum" \
                and not block.label.startswith("GraphicZone"):  # mise en page, tampons, notes manuscrites, images : ne coupent pas le texte
            self.last_target = target
        if ET.QName(target).localname in {"p", "ab", "quote"} and not block.label.startswith(("MarginTextZone", "GraphicZone")):
            self.last_text_element = target  # (la suite du texte ne continue jamais une note de marge ni une legende)
            self.last_text_block = block
        if self.last_target is target:
            self.margin_notes = []

    def add_margin_note(self, block: AltoBlock) -> None:
        """Ajoute une note de marge imprimee sans fermer le paragraphe ouvert.

        La note suit le paragraphe dans la division ; si ce paragraphe continue ensuite (page suivante), elle y
        entre a sa place, avant la suite du texte. En tete de page, elle attend le saut de page.

        :param block: bloc ALTO MarginTextZone-*.
        :type block: AltoBlock

        :return: None; modifie le contexte TEI courant.
        :rtype: None
        """
        spec = LADAS_TO_TEI.get(block.label, TeiElementSpec(("note",)))
        wrapped = spec.wrapper_path == ("note",)
        note = self.open_note if wrapped else None
        if note is None:
            note = ET.Element(qname("note"), {} if wrapped else dict(spec.attrs))
            if self.pending_pb is not None:
                self.pending_notes.append(note)
            else:
                (self.margin_notes or [self.last_text_element])[-1].addnext(note)
                self.margin_notes.append(note)
        self.open_note = note if wrapped else None
        self.open_list = None
        target = ET.SubElement(note, qname(spec.path[0]), dict(spec.attrs)) if wrapped else note
        lines = lines_for_output(block)
        if ET.QName(target).localname == "lg":
            add_verse_lines(target, lines)
        else:
            add_lines(target, lines)
        self.remember_block(block, target)

    def add_theatre_block(self, block: AltoBlock) -> bool:
        """Convertit un bloc selon les regles du mode theatre.

        :param block: bloc ALTO a traiter comme locuteur, replique ou didascalie.
        :type block: AltoBlock

        :return: True si le bloc a ete traite par le mode theatre, sinon False.
        :rtype: bool
        """
        # En mode theatre, les titres deviennent des locuteurs.
        if block.label == "RunningTitleZone":
            milestone, running_title = theatre_running_title_elements(block)
            if milestone is not None:
                self.current_div.append(milestone)
            self.current_div.append(running_title)
            self._reset_inline_containers()
            self.open_speech = None
            return True

        if block.label == "MainZone-Head":
            speech = ET.SubElement(self.current_div, qname("sp"))
            speaker = ET.SubElement(speech, qname("speaker"))
            add_lines(speaker, block.lines)
            self.open_speech = speech
            self._reset_text_context()
            self._reset_inline_containers()
            return True

        if block.label == "MainZone-Lg":
            lg = ET.SubElement(self.speech_parent(), qname("lg"))
            add_verse_lines(lg, block.lines)
            self.insert_drop_capital(lg, 0)
            self.remember_block(block, lg)
            self._reset_text_context()
            return True

        if block.label == "MainZone-PStyled":
            stage = ET.SubElement(self.speech_parent(), qname("stage"))
            add_lines(stage, block.lines)
            self.insert_drop_capital(stage, 0)
            self.remember_block(block, stage)
            self._reset_text_context()
            return True

        if block.label in THEATRE_PARAGRAPH_LABELS:
            paragraph = ET.SubElement(self.speech_parent(), qname("p"), theatre_paragraph_attrs(block.label))
            add_lines(paragraph, block.lines)
            self.insert_drop_capital(paragraph, 0)
            self.remember_block(block, paragraph)
            self.last_text_element = paragraph
            self.last_text_block = block
            return True

        return False

    def insert_drop_capital(self, target: ET._Element, first_child: int) -> None:
        """Insere la lettrine en attente au debut de la premiere ligne ajoutee a target.

        :param target: element TEI qui vient de recevoir les lignes du bloc.
        :type target: ET._Element
        :param first_child: index du premier enfant ajoute (le <lb/> de la premiere ligne).
        :type first_child: int

        :return: None; modifie target.
        :rtype: None
        """
        if self.pending_drop_capital is None:
            return
        hi = drop_capital_element(self.pending_drop_capital)
        self.pending_drop_capital = None
        if len(target) > first_child and ET.QName(target[first_child]).localname == "l":
            target, first_child = target[first_child], 0
        if len(target) > first_child and ET.QName(target[first_child]).localname == "lb":
            lb = target[first_child]
            hi.tail, lb.tail = lb.tail, None
            lb.addnext(hi)
        else:
            hi.tail, target.text = target.text, None
            target.insert(0, hi)

    def open_paragraph(self) -> bool:
        """Dit si le dernier element ecrit est un paragraphe qui peut encore continuer (hors page de titre).

        :return: True si un tampon ou une note manuscrite peut y etre pose.
        :rtype: bool
        """
        element = self.last_text_element
        if element is None or element is not self.last_target:
            return False
        return not any(a.get("type") == "titlePage" for a in element.iterancestors(qname("div")))

    def place_pb(self, inside: ET._Element | None = None, before: ET._Element | None = None) -> None:
        """Place le <pb/> en attente au debut du contenu de la page.

        :param inside: element dont le texte continue sur la nouvelle page (pb ajoute a la fin).
        :type inside: ET._Element | None
        :param before: premier element cree sur la nouvelle page (pb insere avant son ancetre de niveau bloc).
        :type before: ET._Element | None

        :return: None; modifie l'arbre TEI.
        :rtype: None
        """
        if self.pending_pb is None:
            return
        page_start = [self.pending_pb, *self.pending_notes]
        self.pending_pb, self.pending_notes = None, []
        if inside is not None:
            inside.extend(page_start)
            return
        node = before
        # (un tampon ou une note dans un paragraphe ouvert : le saut de page le precede, dans ce paragraphe)
        while node.getparent() is not None and node.getparent() is not self.last_text_element and ET.QName(node.getparent()).localname not in {"div", "body"}:
            node = node.getparent()
        for element in page_start:
            node.addprevious(element)
        # saut de page pose hors du paragraphe ouvert (page sans texte : note manuscrite, tampon) : la page
        # suivante ne doit plus remettre son saut de page dans ce paragraphe, avant celui-ci
        if node.getparent() is not self.last_text_element:
            self.last_target = page_start[0]

    def flush_pb(self) -> None:
        """Ajoute le <pb/> en attente a la division courante.

        :return: None; modifie la division courante.
        :rtype: None
        """
        if self.pending_pb is not None:
            self.current_div.append(self.pending_pb)
            self.current_div.extend(self.pending_notes)
            self.pending_notes = []
            self.last_target = self.pending_pb  # le texte qui suit vient apres ce saut de page
            self.margin_notes = []
            self.pending_pb = None

    def flush_drop_capital(self) -> None:
        """Ajoute telle quelle une lettrine restee sans bloc de texte.

        :return: None; modifie la division courante.
        :rtype: None
        """
        if self.pending_drop_capital is not None:
            self.flush_pb()
            self.current_div.append(drop_capital_element(self.pending_drop_capital))
            self.pending_drop_capital = None

    def speech_parent(self) -> ET._Element:
        """Retourne le parent ou ajouter une replique de theatre.

        :param self: contexte de conversion courant.
        :type self: objet courant

        :return: Element <sp> ouvert, ou current_div si aucune replique n'est ouverte.
        :rtype: ET._Element
        """
        if self.open_speech is not None:
            return self.open_speech
        return self.current_div

    def remember_block(self, block: AltoBlock, element: ET._Element) -> None:
        """Memorise le dernier element TEI cree pour un label.

        :param block: bloc ALTO source.
        :type block: AltoBlock
        :param element: element TEI cree pour ce bloc.
        :type element: ET._Element

        :return: None; met a jour last_by_label.
        :rtype: None
        """
        self.last_by_label[block.label] = element

    def _reset_text_context(self) -> None:
        """Oublie le dernier element textuel.

        :param self: contexte de conversion courant.
        :type self: objet courant

        :return: None; remet last_text_element et last_text_block a None.
        :rtype: None
        """
        self.last_text_element = None
        self.last_text_block = None

    def parent_for(self, block: AltoBlock, spec: TeiElementSpec) -> ET._Element:
        """Choisit le parent TEI dans lequel inserer le bloc.

        :param block: bloc ALTO a inserer.
        :type block: AltoBlock
        :param spec: mapping TEI associe au label du bloc.
        :type spec: TeiElementSpec

        :return: Element TEI parent a utiliser.
        :rtype: ET._Element
        """
        # Les notes marginales successives restent dans la meme note.
        if block.label.startswith("MarginTextZone-") and spec.wrapper_path == ("note",):
            if self.open_note is None:
                self.open_note = ET.SubElement(self.current_div, qname("note"))
            self.open_list = None
            return self.open_note

        if block.label not in {"MarginTextZone-P", "MarginTextZone-PLabelled", "MarginTextZone-PStructured"}:
            self.open_note = None

        cumulative_parent = self.cumulative_parent(block.label)
        if cumulative_parent is not None:
            return cumulative_parent

        if block.label == "MainZone-Head" and self.can_merge_head(block):
            return self.current_div

        # Les items consecutifs partagent la meme liste.
        if block.label == "MainZone-Item":
            if self.open_list is None:
                numbering = item_numbering(block)
                if numbering:
                    ET.SubElement(self.current_div, qname("fw"), type="numbering").text = numbering
                self.open_list = ET.SubElement(self.current_div, qname("list"))
            return self.open_list
        self.open_list = None

        # Un nouveau titre principal ouvre une nouvelle division si la precedente contient deja du texte.
        if block.label == "MainZone-Head" and div_has_content(self.current_div):
            self.current_div = ET.SubElement(self.div_parent, qname("div"))
        elif block.label in {"Article", "Article-MultipleCol"}:
            if self.current_div.get("type") == "article" and self.current_div.getparent() is not None:
                self.current_div = self.current_div.getparent()
            self.current_div = ET.SubElement(self.current_div, qname("div"), dict(spec.attrs))
            self.last_article = self.current_div
            return self.current_div
        elif block.label == "Article-Continued":
            article = nearest_article(self.current_div)
            if article is not None:
                self.last_article = article
                return article
            if self.last_article is not None:
                self.current_div = self.last_article
                return self.last_article
            self.current_div = ET.SubElement(self.current_div, qname("div"), dict(spec.attrs))
            self.last_article = self.current_div
            return self.current_div

        return self.current_div

    def target_for(self, parent: ET._Element, block: AltoBlock, spec: TeiElementSpec) -> ET._Element:
        """Cree ou retrouve l'element TEI qui recevra le texte du bloc.

        :param parent: element TEI parent.
        :type parent: ET._Element
        :param block: bloc ALTO a convertir.
        :type block: AltoBlock
        :param spec: mapping TEI associe au label du bloc.
        :type spec: TeiElementSpec

        :return: Element TEI cible a remplir.
        :rtype: ET._Element
        """
        # Les conteneurs d'article sont deja crees par parent_for().
        if block.label in {"Article", "Article-Continued", "Article-MultipleCol"}:
            return parent
        # Chaque zone de titre fait son <head> ; seul un mot coupe d'une zone a l'autre les reunit.
        if (block.label == "MainZone-Head" and self.can_merge_head(block)
                and "".join(self.current_div[-1].itertext()).rstrip().endswith(("¬", "-"))):
            return self.current_div[-1]

        # Un titre de partie graphique va dans la premiere partie encore sans titre.
        if block.label == "GraphicZone-Head":
            graphic_part = self.next_graphic_part_without_head()
            if graphic_part is not None:
                return ET.SubElement(graphic_part, qname("head"), dict(spec.attrs))
        if block.label == "MainZone-Item":
            return ET.SubElement(parent, qname("item"))
        if block.label == "DigitizationArtefactZone" and self.open_paragraph():  # sinon il irait dans un paragraphe d'une page antérieure
            return ET.SubElement(self.last_text_element, qname("fw"), dict(spec.attrs))
        if block.label == "QuireMarksZone" and self.open_paragraph():  # signature, réclame : au bas de sa page, pas après la fin du paragraphe
            return ET.SubElement(self.last_text_element, qname("fw"), dict(spec.attrs))
        if block.label in {"StampZone", "SealZone"} and self.open_paragraph():  # tampon au bas d'une page : à sa place dans le texte
            return ET.SubElement(self.last_text_element, qname("stamp"), dict(spec.attrs))
        if block.label == "MarginTextZone-ManuscriptAddendum" and self.open_paragraph():  # note manuscrite : de meme, sur sa page
            return ET.SubElement(self.last_text_element, qname("note"), dict(spec.attrs))
        target_parent = parent
        if spec.wrapper_path and spec.wrapper_path != ("note",):
            for tag in spec.wrapper_path:
                target_parent = ET.SubElement(target_parent, qname(tag))
        for depth, tag in enumerate(spec.path):
            attrs = dict(spec.attrs) if depth == 0 else {}
            target_parent = ET.SubElement(target_parent, qname(tag), attrs)
        if block.label == "GraphicZone-Part":
            self.graphic_part_targets.append(target_parent)
        return target_parent

    def target_for_labelled_head(
        self,
        parent: ET._Element,
        block: AltoBlock,
        spec: TeiElementSpec,
    ) -> ET._Element:
        """Separe un titre dont la derniere ligne est une etiquette.

        :param parent: element TEI parent.
        :type parent: ET._Element
        :param block: bloc MainZone-Head contenant titre et etiquette.
        :type block: AltoBlock
        :param spec: mapping TEI du titre.
        :type spec: TeiElementSpec

        :return: Paragraphe TEI qui recevra la ligne d'etiquette.
        :rtype: ET._Element
        """
        head = ET.SubElement(parent, qname("head"), dict(spec.attrs))
        add_lines(head, block.lines[:-1])
        labelled = ET.SubElement(parent, qname("p"), rend="labelled")
        self.last_text_element = labelled
        return labelled

    def add_column_milestone(self, block: AltoBlock, target: ET._Element) -> None:
        """Ajoute un jalon de colonne au debut d'une nouvelle colonne.

        :param block: bloc ALTO avec colonne detectee.
        :type block: AltoBlock
        :param target: element TEI dans lequel ajouter le jalon.
        :type target: ET._Element

        :return: None; ajoute un milestone si necessaire.
        :rtype: None
        """
        if block.column is None or block.column in self.column_breaks or block.label.startswith("MarginTextZone"):
            return  # (une note de marge n'est pas le debut d'une colonne)
        if ET.QName(target).localname not in {"p", "ab", "quote"}:
            return
        target.append(ET.Element(qname("milestone"), unit="column", n=str(block.column)))
        self.column_breaks.add(block.column)

    def can_merge_head(self, block: AltoBlock) -> bool:
        """Verifie si un titre suit directement un autre titre (meme division).

        :param block: bloc ALTO courant.
        :type block: AltoBlock

        :return: True si le titre reste dans la division du titre precedent.
        :rtype: bool
        """
        if block.label != "MainZone-Head" or len(self.current_div) == 0:
            return False
        return ET.QName(self.current_div[-1]).localname == "head" and not div_has_section_content(self.current_div)

    def should_continue_previous_text(self, block: AltoBlock) -> bool:
        """Decide si un bloc continue le dernier element textuel.

        :param block: bloc ALTO courant.
        :type block: AltoBlock

        :return: True si le texte doit etre ajoute au paragraphe precedent.
        :rtype: bool
        """
        if self.last_text_element is None:
            return False
        # un autre bloc (vers, titre, page sans texte...) est venu apres ce paragraphe : le continuer
        # mettrait la suite du texte avant ce bloc
        if self.last_target is not None and self.last_text_element is not self.last_target:
            return False
        if block.label == "MainZone-Continued":
            return True
        if block.label != "MainZone-P" or self.last_text_block is None or self.margin_notes:
            return False
        if block.column is not None:
            return False
        if self.last_text_block.label != "MainZone-P" or block.column != self.last_text_block.column:
            return False
        if block.vpos is None or self.last_text_block.vpos is None:
            return False
        return 0 < block.vpos - self.last_text_block.vpos < 55

    def next_graphic_part_without_head(self) -> ET._Element | None:
        """Trouve la prochaine partie graphique sans titre.

        :param self: contexte de conversion courant.
        :type self: objet courant

        :return: Element graphique sans <head>, ou None.
        :rtype: ET._Element | None
        """
        for part in self.graphic_part_targets:
            if not part.xpath("./tei:head", namespaces={"tei": TEI_NS}):
                return part
        return None

    def cumulative_parent(self, label: str) -> ET._Element | None:
        """Retrouve le dernier parent compatible avec un label cumulatif.

        :param label: label LADaS du bloc courant.
        :type label: str

        :return: Element TEI parent trouve, ou None.
        :rtype: ET._Element | None
        """
        parent_labels = CUMULATIVE_PARENT_LABELS.get(label)
        if not parent_labels:
            return None
        for previous_label in reversed(list(self.last_by_label)):
            if previous_label in parent_labels:
                return self.last_by_label[previous_label]
        return None

    def _reset_inline_containers(self) -> None:
        """Ferme les conteneurs inline gardes en memoire.

        :param self: contexte de conversion courant.
        :type self: objet courant

        :return: None; remet open_note et open_list a None.
        :rtype: None
        """
        self.open_note = None
        self.open_list = None


BETWEEN_PARTS = {"pb", "fw", "milestone", "note", "stamp", "figure", "gap"}  # entre les deux moities d'un texte coupe


def join_continued(root: ET._Element) -> int:
    """Rattache les suites de texte (MainZone-Continued) restees seules dans un <ab rend="continued">.

    La conversion ne continue qu'un paragraphe ecrit juste avant. Un article de liste ou une date coupes par la page, un
    paragraphe suivi d'une page blanche, photographiee deux fois ou illustree, gardaient leur suite a part : « le hu¬ » puis
    « guenot ». Les sauts de page, notes et images qui les separent entrent a leur place dans le texte.
    Apres un vers, un titre ou une signature, rien ne dit ce que la suite continue : elle reste a part.

    :param root: racine TEI, modifiee sur place.
    :type root: ET._Element

    :return: Nombre de suites rattachees.
    :rtype: int
    """
    joined = 0
    for part in list(root.iter(qname("ab"))):
        if part.get("rend") != "continued":
            continue
        between, element = [], part.getprevious()
        while element is not None and isinstance(element.tag, str) and ET.QName(element).localname in BETWEEN_PARTS:
            between.insert(0, element)
            element = element.getprevious()
        if element is not None and element.tag == qname("list") and len(element):
            element = element[-1]
        if element is None or element.tag not in {qname(tag) for tag in ("p", "ab", "quote", "item", "dateline")}:
            continue
        element.extend(between)
        if part.text and len(element):
            element[-1].tail = (element[-1].tail or "") + part.text
        elif part.text:
            element.text = (element.text or "") + part.text
        element.extend(list(part))
        part.getparent().remove(part)
        joined += 1
    return joined


def nearest_article(element: ET._Element) -> ET._Element | None:
    """Remonte l'arbre TEI jusqu'au div article le plus proche.

    :param element: element TEI de depart.
    :type element: ET._Element

    :return: Element div type="article" le plus proche, ou None.
    :rtype: ET._Element | None
    """
    current = element
    while current is not None:
        if ET.QName(current).localname == "div" and current.get("type") == "article":
            return current
        current = current.getparent()
    return None


def div_has_section_content(div: ET._Element) -> bool:
    """Verifie si une division contient deja du contenu principal.

    :param div: element TEI <div> a inspecter.
    :type div: ET._Element

    :return: True si la division contient un paragraphe, une liste ou un bloc proche.
    :rtype: bool
    """
    section_tags = {"p", "ab", "address", "quote", "lg", "list", "signed", "dateline"}
    for child in div:
        if ET.QName(child).localname in section_tags:
            return True
    return False


def div_has_content(div: ET._Element) -> bool:
    """Verifie si une division contient autre chose que des elements de mise en page.

    :param div: element TEI <div> a inspecter.
    :type div: ET._Element

    :return: True si la division contient un element autre que pb, fw, milestone.
    :rtype: bool
    """
    return any(ET.QName(child).localname not in {"pb", "fw", "milestone"} for child in div)


def lines_for_output(block: AltoBlock) -> tuple[str, ...]:
    """Prepare les lignes a ecrire dans le TEI.

    :param block: bloc ALTO source.
    :type block: AltoBlock

    :return: Lignes OCR a ecrire, parfois nettoyees ou videes selon le label.
    :rtype: tuple[str, ...]
    """
    if block.label in EMPTY_TEXT_CONTAINER_LABELS:
        return ()
    if block.label == "MainZone-Item":
        return strip_item_numbering(block.lines)
    return block.lines


def is_labelled_head_tail(block: AltoBlock) -> bool:
    """Detecte un titre dont la derniere ligne est une etiquette.

    :param block: bloc ALTO a tester.
    :type block: AltoBlock

    :return: True si le bloc est un MainZone-Head termine par une ligne entre parentheses.
    :rtype: bool
    """
    return bool(
        block.label == "MainZone-Head"
        and block.lines
        and block.lines[-1].lstrip().startswith("(")
    )


THEATRE_PARAGRAPH_LABELS = {
    "MainZone-P",
    "MainZone-PLabelled",
    "MainZone-PQuoted",
    "MainZone-PStructured",
    "MainZone-Continued",
}


def theatre_paragraph_attrs(label: str) -> dict[str, str]:
    """Donne les attributs TEI d'un paragraphe de theatre.

    :param label: label LADaS du paragraphe.
    :type label: str

    :return: Dictionnaire d'attributs XML pour le <p>.
    :rtype: dict[str, str]
    """
    if label == "MainZone-PLabelled":
        return {"rend": "labelled"}
    if label == "MainZone-PQuoted":
        return {"rend": "quoted"}
    if label == "MainZone-PStructured":
        return {"rend": "structured"}
    if label == "MainZone-Continued":
        return {"rend": "continued"}
    return {}


def item_numbering(block: AltoBlock) -> str | None:
    """Extrait la numerotation initiale d'un item.

    :param block: bloc MainZone-Item.
    :type block: AltoBlock

    :return: Numerotation trouvee, ou None.
    :rtype: str | None
    """
    if not block.lines:
        return None
    match = re.match(r"\s*(\d+\s*[—-])\s*(.*)", block.lines[0])
    if not match:
        return None
    return match.group(1).strip()


def strip_item_numbering(lines: tuple[str, ...]) -> tuple[str, ...]:
    """Supprime la numerotation au debut d'un item.

    :param lines: lignes OCR de l'item.
    :type lines: tuple[str, ...]

    :return: Lignes sans numero initial sur la premiere ligne.
    :rtype: tuple[str, ...]
    """
    if not lines:
        return lines
    first = re.sub(r"^\s*\d+\s*[—-]\s*", "", lines[0])
    return (first, *lines[1:])


def add_lines(element: ET._Element, lines: Iterable[str], use_lb: bool = True) -> None:
    """Ajoute des lignes de texte dans un element TEI.

    :param element: element TEI a remplir.
    :type element: ET._Element
    :param lines: lignes de texte a ajouter.
    :type lines: Iterable[str]
    :param use_lb: ajoute un <lb/> avant chaque ligne si True ; sinon les lignes sont separees par une espace.
    :type use_lb: bool

    :return: None; modifie element en place.
    :rtype: None
    """
    if not use_lb:
        element.text = " ".join(filter(None, (element.text, *lines)))  # (jamais dans le tail : hors de l'element)
        return
    for line in lines:
        ET.SubElement(element, qname("lb")).tail = line


def verse_text_ends_hyphen(verse: ET._Element) -> bool:
    """Dit si le vers en cours finit par une coupure de mot (¬ ou -).

    :param verse: element <l> en cours.
    :type verse: ET._Element

    :return: True si sa derniere ligne finit par une coupure.
    :rtype: bool
    """
    last = verse[-1].tail if len(verse) else verse.text
    return (last or "").rstrip().endswith(("¬", "-"))


def add_verse_lines(element: ET._Element, lines: Iterable[str]) -> None:
    """Ajoute des vers dans un groupe de vers.

    :param element: element TEI <lg>.
    :type element: ET._Element
    :param lines: lignes OCR a convertir en vers.
    :type lines: Iterable[str]

    :return: None; ajoute un <l> par vers.
    :rtype: None
    """
    lines = list(lines)
    textes = [line.strip() for line in lines]
    # longueur d'un vers entier de la strophe : celle des lignes qui ne sont pas des bouts de vers
    plein = max([len(t) for t in textes if not t[:1].islower()] or [len(t) for t in textes] or [0])
    verse, longueur = None, 0
    for line, texte in zip(lines, textes):
        # fin de vers rejetee a la ligne (« trousser bagage, », « dif¬ / famans ») : courte, sans capitale,
        # et le vers recompose ne depasse pas un vers entier de la strophe (ou le mot y est coupe). Un vers
        # court qui alterne avec des vers longs (« qu'il baigne ») ferait un vers trop long : il garde son <l>.
        # Un mot coupe (« de Lan¬ / guedoc seconde, », a cote d'une lettrine) continue toujours le meme vers.
        rejet = verse is not None and texte[:1].islower() and (verse_text_ends_hyphen(verse) or (
            len(texte) < 0.7 * longueur and longueur + len(texte) <= 1.15 * plein))
        if not rejet:
            verse, longueur = ET.SubElement(element, qname("l")), len(texte)
        else:
            longueur += len(texte)
        lb = ET.SubElement(verse, qname("lb"))
        lb.tail = line


def theatre_running_title_elements(block: AltoBlock) -> tuple[ET._Element | None, ET._Element]:
    """Separe le numero de page du titre courant en mode theatre.

    :param block: bloc RunningTitleZone de theatre.
    :type block: AltoBlock

    :return: Tuple avec milestone de page optionnel et element <fw>.
    :rtype: tuple[ET._Element | None, ET._Element]
    """
    lines = list(block.lines)
    first_line = lines[0] if lines else ""
    match = re.match(r"\s*(\d+)\s+(.+)", first_line)
    milestone = None
    if match:
        milestone = ET.Element(qname("milestone"), unit="page", n=match.group(1))
        lines[0] = match.group(2)
    running_title = ET.Element(qname("fw"), type="runningTitle")
    add_lines(running_title, lines, use_lb=False)
    return milestone, running_title


def numbering_element(block: AltoBlock) -> ET._Element:
    """Convertit un bloc de numerotation en TEI.

    :param block: bloc ALTO NumberingZone.
    :type block: AltoBlock

    :return: Element milestone si c'est un numero de page, sinon element <fw>.
    :rtype: ET._Element
    """
    text = block.text
    page_number = re.search(r"\d+", text or "")
    if page_number and re.fullmatch(r"[\W_]*\d+[\W_]*", text):
        return ET.Element(qname("milestone"), unit="page", n=page_number.group())
    fw = ET.Element(qname("fw"), type="numbering")
    add_lines(fw, block.lines, use_lb=False)
    return fw


def drop_capital_element(block: AltoBlock) -> ET._Element:
    """Cree l'element TEI d'une lettrine.

    :param block: bloc lettrine.
    :type block: AltoBlock

    :return: Element <hi rend="drop-capital">.
    :rtype: ET._Element
    """
    hi = ET.Element(qname("hi"), rend="drop-capital")
    hi.text = "".join(line.strip() for line in block.lines)
    return hi


def page_break(page: AltoPage) -> ET._Element:
    """Cree un saut de page TEI.

    :param page: page ALTO source.
    :type page: AltoPage

    :return: Element TEI <pb> avec attribut facs.
    :rtype: ET._Element
    """
    pb = ET.Element(qname("pb"))
    pb.set("facs", page.source.name)
    return pb


def build_header(title: str, metadata: dict[str, str]) -> ET._Element:
    """Construit l'en-tete TEI minimal.

    :param title: titre par defaut du document.
    :type title: str
    :param metadata: metadonnees selectionnees depuis le CSV.
    :type metadata: dict[str, str]

    :return: Element TEI <teiHeader>.
    :rtype: ET._Element
    """
    header = ET.Element(qname("teiHeader"))
    file_desc = ET.SubElement(header, qname("fileDesc"))
    title_stmt = ET.SubElement(file_desc, qname("titleStmt"))
    ET.SubElement(title_stmt, qname("title")).text = metadata.get("title", title)
    if metadata.get("author"):
        ET.SubElement(title_stmt, qname("author")).text = metadata["author"]
    resp_stmt = ET.SubElement(title_stmt, qname("respStmt"))
    resp_stmt.set(f"{{{XML_NS}}}id", "resp1")
    ET.SubElement(resp_stmt, qname("resp")).text = "Encoding"
    ET.SubElement(resp_stmt, qname("persName")).text = metadata.get("encoder", "Juliette Janes")
    # TEI : un editeur d'abord, puis la date et <availability> ; sans editeur, seulement un paragraphe.
    publication_stmt = ET.SubElement(file_desc, qname("publicationStmt"))
    publication = ET.Element(qname("p"))
    publication.text = metadata.get("publication", "Generated from LADaS-annotated ALTO")
    if metadata.get("publisher"):
        ET.SubElement(publication_stmt, qname("publisher")).text = metadata["publisher"]
        if metadata.get("date"):
            publication_stmt.append(date_element(metadata["date"]))
        ET.SubElement(publication_stmt, qname("availability")).append(publication)
    else:
        publication_stmt.append(publication)
        if metadata.get("date"):
            publication.text += " "
            publication.append(date_element(metadata["date"]))
    source_desc = ET.SubElement(file_desc, qname("sourceDesc"))
    ET.SubElement(source_desc, qname("p")).text = metadata.get("source", "LADaS")
    revision = ET.SubElement(header, qname("revisionDesc"))
    change = ET.SubElement(revision, qname("change"), when=str(date.today()), who="#resp1")
    change.text = "Generation du XML TEI depuis ALTO annote LADaS"
    return header


def date_element(value: str) -> ET._Element:
    """Cree un element <date> ; @when seulement pour une date normalisee (AAAA, AAAA-MM ou AAAA-MM-JJ).

    :param value: date lue dans les metadonnees.
    :type value: str

    :return: Element TEI <date>.
    :rtype: ET._Element
    """
    attrs = {"when": value} if re.fullmatch(r"\d{4}(-\d{2}(-\d{2})?)?", value) else {}
    element = ET.Element(qname("date"), attrs)
    element.text = value
    return element


def document_title(pages: Sequence[AltoPage]) -> str:
    """Deduit un titre depuis les pages ALTO.

    :param pages: pages ALTO deja lues.
    :type pages: Sequence[AltoPage]

    :return: Titre tire du premier nom de fichier, ou ladas2tei.
    :rtype: str
    """
    if not pages:
        return "ladas2tei"
    first = pages[0].source.stem
    return re.sub(r"_f?\d+$", "", first) or first


def write_tei(tree: ET._ElementTree, output: str | Path) -> None:
    """Ecrit un arbre TEI sur disque.

    :param tree: arbre XML TEI a serialiser.
    :type tree: ET._ElementTree
    :param output: chemin du fichier XML de sortie.
    :type output: str | Path

    :return: None; cree les dossiers parents et ecrit le fichier.
    :rtype: None
    """
    output_path = Path(output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tree.write(str(output_path), encoding="UTF-8", xml_declaration=True, pretty_print=True)
