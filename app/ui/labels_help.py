"""The texts behind the "?" on the Labels page: what cannot be seen by looking at it."""
from __future__ import annotations

from app.ui.dwc_help import explain

TEXTS: dict[str, tuple[str, ...]] = {
    "Print queue": (
        "All labels waiting to be printed, on one sheet. They stay here until you print or clear them, also when "
        "you close the app.",
        "data: labels with locality, date and collector. det: identification (determination) labels. id: identifier "
        "labels with catalog number and QR code.",
        "Only the Mounting Session adds labels by itself, a whole set for each collection object. All others are added when "
        "you ask for them: with the cards below, when you add an updated identification, or with a reprint in Records.",
        "The paper size and the lines around the labels are chosen in Settings, Labels."),
    "The sheet": (
        "This is what will be printed. Click into a data or identification label to change its text, for "
        "example to shorten it.",
        "The change is only for printing, the collection object's record stays as it is. It applies to all labels with "
        "the same text; they light up together when you point at one. Empty a label to get the original text back. "
        "To correct a mistake, change the record instead: the label follows.",
        "Point at a label for more: a larger editor with bold and italic, its collection object in Records, and removing it. "
        "Identifier labels cannot be changed.",
        "Ctrl and the mouse wheel zoom. Drag the empty paper to move it."),
    "Undo": (
        "Takes back the last step on this page, then the one before it: labels you removed, edited, cleared or "
        "printed. If the printer jammed, it brings the whole sheet back.",
        "It remembers the steps only until the page is reloaded or closed."),
    "Clear": (
        "Empties the queue without printing. Your collection objects are not affected, and identifier codes are not lost: you find "
        "them again under Reserved codes.",),
    "Print all": (
        "Makes a PDF of the whole sheet for you to print, and empties the queue. The PDF is also kept with the "
        "previous prints.",
        "Print it at 100 % (“actual size”), not “fit to page”: otherwise the labels come out in the wrong size.",
        "To leave labels out, remove them from the sheet first."),
    "Previous prints": (
        "Every sheet you print is also saved here as a PDF, named by date and time, so that you can print it again.",
        "If the folder grows large, you can delete old prints: the app does not need them, and your collection objects and "
        "their labels are not affected."),
    "Identifier labels": (
        "For collection objects that have their other labels already: print a supply, pin one to each collection object, and "
        "enter its number in Digitization or Import & Assign. In a Mounting Session you do not need "
        "them, it makes its own.",
        "The letters in front of the number are the code of your default collection (Settings)."),
    "The four numbers": (
        "Batches: how often codes were generated. Total codes: all codes there are. Assigned: codes that belong to a "
        "collection object. Staged: codes still free for a collection object, whether their label is printed or not.",),
    "Generate": (
        "Reserves the next free numbers and puts their labels into the print queue. Nothing is printed yet.",
        "Every click takes new numbers. If you only need the same labels again, use Reserved codes below."),
    "Identification labels": (
        "The label shows only what you fill in here. The fields stay filled after adding, for the next name "
        "by the same person.",
        "If the collection objects are in the database, give them the identification in Records, or many at once with "
        "“Add updated identification” in Batch tools. That can print the labels too."),
    "Locality labels": (
        "The text comes from the collecting event: correct it there, not here. Host plants are missing on these labels, "
        "because they belong to a collection object and not to the event.",),
    "Reserved codes": (
        "Identifier codes that no collection object has yet, by the time they were generated.",
        "“Add to print queue” prints the free codes of that batch again, for example when labels got lost. The app does "
        "not know which ones you have printed already, so make sure that no number is on two collection objects."),
}


def help_for(element, title: str):
    return explain(element, title, *TEXTS[title])
