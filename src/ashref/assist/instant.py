"""Short commands that need no service: said in English, French, Arabic or Darija, done at once, also without the internet and without an account.

Only what is meant beyond doubt is taken: the whole sentence has to be such a command. Everything else is a question for the service."""
from __future__ import annotations

import re

SAID = {
    "dark": ("Dark mode is on.", "Le mode sombre est activé.", "الوضع الليلي مشعول."), "light": ("Light mode is on.", "Le mode clair est activé.", "الوضع الفاتح مشعول."),
    "volume": ("The volume is changed.", "Le volume est réglé.", "الصوت تبدّل."), "mute": ("The sound is off.", "Le son est coupé.", "الصوت مطفي."), "unmute": ("The sound is on.", "Le son est rétabli.", "الصوت رجع."),
    "brightness": ("The brightness is changed.", "La luminosité est réglée.", "الضو تاع الشاشة تبدّل."), "night": ("Night light is on.", "L'éclairage nocturne est activé.", "الإضاءة الليلية مشعولة."),
    "nightoff": ("Night light is off.", "L'éclairage nocturne est désactivé.", "الإضاءة الليلية مطفية."), "quiet": ("Do not disturb is on.", "Ne pas déranger est activé.", "عدم الإزعاج مشعول."),
    "quietoff": ("Do not disturb is off.", "Ne pas déranger est désactivé.", "عدم الإزعاج مطفي."), "lock": ("Locking the screen.", "L'écran se verrouille.", "راح نقفل الشاشة."),
    "shot": ("Screenshot saved in Pictures.", "Capture enregistrée dans Pictures.", "صورة الشاشة تحفظت في Pictures."), "undo": ("Taken back.", "C'est annulé.", "رجّعتها كيما كانت."),
    "open": ("Opening it.", "Je l'ouvre.", "راني نفتحو."), "remind": ("I'll remind you.", "Je vous le rappellerai.", "نفكّرك في الوقت."),
}
APPS = {"Files": "files fichiers الملفات ملفات", "Settings": "settings paramètres parametres réglages reglages الاعدادات اعدادات", "Calculator": "calculator calculatrice الحاسبه حاسبه الاله-الحاسبه كالكولاتريس",
        "Calendar": "calendar calendrier agenda التقويم الرزنامه", "Notes": "notes الملاحظات ملاحظات", "Store": "store boutique المتجر متجر", "Terminal": "terminal الطرفيه", "Brave": "browser navigateur internet المتصفح متصفح الانترنت",
        "Weather": "weather météo meteo الطقس الجو", "Spotify": "spotify سبوتيفاي", "Camera": "camera caméra الكاميرا كاميرا"}
OPEN = r"(?:open|start|launch|ouvre|ouvrir|lance|lancer|افتح|حل|شغل|افتحلي|حللي|افتح لي|حل لي)"
ON, OFF = r"(?:on|activer?|active|شعل|شغل|فعل|دير)", r"(?:off|désactiver?|desactiver?|désactive|desactive|coupe|طفي|طفئ|اطفي|نحي|حبس|اوقف|وقف)"
VOLUME, BRIGHT = r"(?:the )?(?:volume|sound|le son|son|le volume|الصوت|صوت|الفوليم)", r"(?:the )?(?:brightness|screen|la luminosité|luminosité|luminosite|la luminosite|ضو الشاشه|الضو|اضاءه الشاشه|السطوع|الشاشه)"
UP = r"(?:turn up|raise|increase|louder|brighter|augmente|augmenter|monte|زيد|زيد في|ارفع|علي|طلع)"
DOWN = r"(?:turn down|lower|decrease|quieter|dimmer|baisse|baisser|diminue|نقص|نقص من|خفض|هبط|اخفض)"
QUIET, NIGHT = r"(?:do not disturb|dnd|ne pas déranger|ne pas deranger|عدم الازعاج|الازعاج)", r"(?:night light|éclairage nocturne|eclairage nocturne|الاضاءه الليليه|ضو الليل)"


def plain(text: str) -> str:
    """One spelling for the many: no vowel signs, one alef, one ya, Latin digits."""
    t = re.sub(r"[\u064b-\u0652\u0640\u200e\u200f]", "", " ".join(text.split()).casefold())
    t = t.translate(str.maketrans("أإآٱىةؤئ٠١٢٣٤٥٦٧٨٩", "اااايهوي0123456789")).replace("’", "'")
    t = re.sub(r"^(?:please|can you|could you|s'il te plaît|s'il te plait|peux-tu|من فضلك|بليز|تقدر|عفاك)\s+", "", t)
    return re.sub(r"\s*(?:please|s'il te plaît|s'il te plait|stp|svp|من فضلك|بليز|عفاك)?\s*[.!؟?،]*$", "", t).strip()


def tongue(text: str) -> int:
    """0 English, 1 French, 2 Arabic: the language of the reply."""
    if re.search(r"[\u0600-\u06ff]", text):
        return 2
    return 1 if re.search(r"[éèêàçùîô]|\b(?:le|la|les|mode sombre|ouvre|lance|mets|baisse|augmente|monte|coupe|active|désactive|dans|rappelle)\b", text.casefold()) else 0


def understand(text: str, app=lambda _n: True) -> tuple[str, dict, str] | None:
    """(action, arguments, what is said about it), or None. `app(name)`: whether such an application is installed."""
    t = plain(text)
    if not t or len(t) > 120:
        return None

    def told(kind):
        return SAID[kind][tongue(text)]

    def fits(p):
        return re.fullmatch(p, t)

    def adjust(what, value, kind):
        return "adjust", {"what": what, "value": value}, told(kind)
    if fits(rf"(?:switch to |turn on |{ON} |mets? (?:le )?|passe en )?(?:the )?(?:dark(?: mode)?|mode sombre|(?:ال)?وضع (?:ال)?(?:ليلي|مظلم|داكن)|دارك مود)(?: on)?"):
        return adjust("theme", "dark", "dark")
    if fits(rf"(?:switch to |turn on |{ON} |mets? (?:le )?|passe en )?(?:the )?(?:light(?: mode)?|mode clair|(?:ال)?وضع (?:ال)?(?:فاتح|نهاري|مضيء)|لايت مود)(?: on)?"):
        return adjust("theme", "light", "light")
    if m := fits(rf"(?:set |mets? |règle |regle |دير |حط |خلي )?{VOLUME}(?: (?:to|at|à|a|في|علي|ل))? ?(\d{{1,3}}) ?%?"):
        return adjust("volume", m[1], "volume") if int(m[1]) <= 100 else None
    if m := fits(rf"(?:set |mets? |règle |regle |دير |حط |خلي )?{BRIGHT}(?: (?:to|at|à|a|في|علي|ل))? ?(\d{{1,3}}) ?%?"):
        return adjust("brightness", m[1], "brightness") if int(m[1]) <= 100 else None
    for what, words, kind in (("volume", VOLUME, "volume"), ("brightness", BRIGHT, "brightness")):
        if fits(rf"{UP} {words}|{words} up") or t == ("louder" if what == "volume" else "brighter"):
            return adjust(what, "up", kind)
        if fits(rf"{DOWN} {words}|{words} down") or t == ("quieter" if what == "volume" else "dimmer"):
            return adjust(what, "down", kind)
    if fits(rf"mute(?: (?:the )?sound)?|(?:turn off |{OFF} ){VOLUME}|coupe(?:r)? le son|اسكت"):
        return adjust("mute", "on", "mute")
    if fits(rf"unmute(?: (?:the )?sound)?|(?:turn on |{ON} |رجع ){VOLUME}|remets? le son"):
        return adjust("mute", "off", "unmute")
    for words, what, kind in ((NIGHT, "night_light", "night"), (QUIET, "do_not_disturb", "quiet")):
        if fits(rf"(?:turn off |{OFF} )(?:l')?{words}|{words} off"):
            return adjust(what, "off", kind + "off")
        if fits(rf"(?:(?:turn on |{ON} )(?:l')?)?{words}(?: on)?"):
            return adjust(what, "on", kind)
    if fits(r"lock(?: the screen| screen| it)?|verrouille(?:r)?(?: l'écran| l'ecran)?|(?:اقفل|بلع|قفل|سكر)(?: الشاشه| البيسي| الجهاز)?"):
        return "lock_screen", {}, told("lock")
    if fits(r"(?:take a |make a )?screenshot|(?:fais une )?capture d'(?:écran|ecran)|(?:دير |خذ |صور )?(?:لقطه شاشه|سكرين شوت|سكرينشوت|الشاشه)"):
        return "take_screenshot", {}, told("shot")
    if fits(r"undo(?: that| it| the last change)?|annule(?:r)?(?: ça| ca)?|(?:رجع|رجعها|تراجع)(?: كيما كانت)?"):
        return "undo_last", {}, told("undo")
    if m := (fits(r"remind me in (\d{1,4}) ?(?:minutes?|mins?|m)(?: (?:to|about|that) (.+))?") or fits(r"rappelle[- ]moi dans (\d{1,4}) ?(?:minutes?|min)(?: (?:de|que) (.+))?")
             or fits(r"(?:فكرني|ذكرني)(?: بعد| في| من بعد)? ?(\d{1,4}) ?(?:دقيقه|دقايق|دقائق|دقيقات)(?: (?:باش|بلي|ب|ان))? ?(.+)?")):
        if 0 < int(m[1]) <= 1440:
            about = (m[2] or "").strip()
            at = text.casefold().rfind(about) if about else -1            # as it was written, where it can be found again
            return "remind", {"minutes": int(m[1]), "about": text[at:at + len(about)] if at >= 0 else about or {0: "Time's up", 1: "C'est l'heure", 2: "وصل الوقت"}[tongue(text)]}, told("remind")
    if m := fits(rf"{OPEN} (?:the |le |la |les |l'|تطبيق |برنامج )?(.{{2,40}})"):
        name = next((a for a, words in APPS.items() if m[1].replace(" ", "-") in words.split()), m[1])
        if name == "Settings":
            return "open_settings", {"page": "home"}, told("open")
        if len(name.split()) <= 3 and app(name):
            return "open_app", {"name": name}, told("open")
    return None
