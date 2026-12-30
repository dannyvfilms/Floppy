// Matching that ignores capitals and accents, for the Alpine filter boxes.
// The same rule as frontend/ui/foldText.mjs and `fold_text` in src/app/text_search.py.
window.floppyFoldText = (value) =>
  String(value ?? "").normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
