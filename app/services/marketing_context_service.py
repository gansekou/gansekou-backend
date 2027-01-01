"""
Contexte structuré d'un prospect : examen, série, niveau, matières,
objectif et besoins.

Il est recalculé à partir des messages déjà enregistrés en base : il
survit donc aux redémarrages sans nouvelle colonne ni migration.
Seules les déductions certaines sont faites ici ; la formulation de la
réponse reste à l'IA.
"""

import re
import unicodedata
from dataclasses import dataclass, field


def normalize(text: str | None) -> str:
    text = unicodedata.normalize("NFKD", (text or "").lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[’`]", "'", text)


LEVEL_LABELS = {
    "6E": "6ème",
    "5E": "5ème",
    "4E": "4ème",
    "3E": "3ème",
    "2NDE": "Seconde",
    "1ERE": "Première",
    "TLE": "Terminale",
}

# Les séries n'existent qu'au second cycle.
SERIES_LEVELS = {"2NDE", "1ERE", "TLE"}

EXAM_LEVELS = {"Baccalauréat": "TLE", "Probatoire": "1ERE", "BEPC": "3E"}

_SERIES = r"(a4|ti|c|d)(?![\w'])"

_LEVEL_PATTERNS = (
    ("6E", r"\b(6 ?(e|eme)|sixieme)\b"),
    ("5E", r"\b(5 ?(e|eme)|cinquieme)\b"),
    ("4E", r"\b(4 ?(e|eme)|en quatrieme|classe de quatrieme)\b"),
    ("3E", r"\b(3 ?(e|eme)|en troisieme|classe de troisieme)\b"),
    ("2NDE", r"\b(2 ?nde|(en|classe de) seconde|seconde " + _SERIES + r")\b"),
    (
        "1ERE",
        r"\b((en|classe de) (1 ?ere|premiere)"
        r"|(1 ?ere|premiere) " + _SERIES + r")\b",
    ),
    ("TLE", r"\b(terminale|tle)\b"),
)

_EXAM_PATTERNS = (
    ("Baccalauréat", r"\b(bac|baccalaureat)\b"),
    ("Probatoire", r"\b(probatoire|proba (?=(a4|ti|c|d)\b))"),
    ("BEPC", r"\bbepc\b"),
)

_SERIES_AFTER = (
    r"\b(?:bac|baccalaureat|probatoire|terminale|tle|premiere|1 ?ere|"
    r"seconde|2 ?nde|serie)\s+(?:serie\s+)?" + _SERIES
)

# Clé canonique -> variantes écrites par les prospects.
SUBJECT_ALIASES = {
    "Mathématiques": r"math(s|ematiques?|ematics)?",
    "Physique": r"physiques?|physics",
    "Chimie": r"chimie|chemistry",
    "PCT": r"pct",
    "SVTEEHB": r"svt(eehb)?|biologie",
    "Informatique": r"informatique|computer science",
    "Philosophie": r"philo(sophie)?|philosophy",
    "Anglais": r"anglais",
    "Allemand": r"allemand",
    "Espagnol": r"espagnol",
    "Littérature": r"litterature|literature",
    "Langue Française": r"francais|langue francaise",
    "Histoire": r"histoire|history",
    "Géographie": r"geographie|geography",
}

_NEEDS = {
    "COURS": r"\b(cours|lecons?|lessons?)\b",
    "EXERCICE": r"\b(exercices?|exercises?|td)\b",
    "SUJET": r"\b(sujets?|epreuves?|annales|past papers?)\b",
    "LIVRE": r"\b(livres?|manuels?|annales|books?)\b",
}

_FORMATS = {
    "VIDEO": r"\b(videos?)\b",
    "AUDIO": r"\b(audios?)\b",
    "PDF": r"\bpdf\b",
}

_NEGATION = r"(\bpas|\bplus|\bnot)\s+(\w+\s+){0,2}$"


def _find(pattern: str, text: str):
    """Première occurrence qui n'est pas niée (« pas en terminale »)."""

    for match in re.finditer(pattern, text):
        if not re.search(_NEGATION, text[: match.start()]):
            return match

    return None


def parse_school_class(text: str) -> tuple[str | None, str | None, str | None]:
    """Retourne (examen, niveau, série) explicitement déductibles."""

    text = normalize(text)
    exam = next(
        (name for name, p in _EXAM_PATTERNS if _find(p, text)), None
    )
    level = next(
        (code for code, p in _LEVEL_PATTERNS if _find(p, text)), None
    )
    level = level or EXAM_LEVELS.get(exam)

    match = _find(_SERIES_AFTER, text)
    series = match.group(1).upper() if match else None

    return exam, level, series


@dataclass
class ProspectContext:
    exam: str | None = None
    level: str | None = None
    series: str | None = None
    subjects: list[str] = field(default_factory=list)
    needs: list[str] = field(default_factory=list)
    formats: list[str] = field(default_factory=list)

    @property
    def level_label(self) -> str | None:
        if not self.level:
            return None

        return " ".join(filter(None, [LEVEL_LABELS[self.level], self.series]))

    @property
    def objective(self) -> str | None:
        return f"Préparation : {self.exam}" if self.exam else None

    def as_dict(self) -> dict:
        known = {
            "examen": self.exam,
            "serie": self.series,
            "niveau": self.level_label,
            "matieres": self.subjects or None,
            "objectif": self.objective,
            "besoins": self.needs or None,
            "formats": self.formats or None,
        }

        return {key: value for key, value in known.items() if value}

    def summary(self) -> str:
        return ", ".join(
            filter(None, [self.level_label, *self.subjects])
        )

    def update(self, message: str, subject_names: tuple[str, ...] = ()) -> None:
        """Le message le plus récent l'emporte."""

        text = normalize(message)
        exam, level, series = parse_school_class(message)

        # « C » seul, en réponse à une question sur la série.
        bare = re.fullmatch(r"\W*(?:serie\s+)?" + _SERIES + r"\W*", text)
        if bare and self.level in SERIES_LEVELS:
            series = bare.group(1).upper()

        if level and level != self.level:
            # Nouvelle classe : l'ancien examen et l'ancienne série
            # ne sont plus forcément vrais.
            self.level, self.exam = level, None
            if level not in SERIES_LEVELS:
                self.series = None

        self.exam = exam or self.exam
        self.series = series or self.series

        patterns = dict(SUBJECT_ALIASES)
        for name in subject_names:
            if name not in patterns:
                patterns[name] = re.escape(normalize(name))

        subjects = [
            name
            for name, pattern in patterns.items()
            if _find(rf"\b({pattern})\b", text)
        ]
        self.subjects = subjects or self.subjects

        needs = [
            code for code, pattern in _NEEDS.items() if _find(pattern, text)
        ]
        self.needs = needs or self.needs

        formats = [
            code for code, pattern in _FORMATS.items() if _find(pattern, text)
        ]
        self.formats = formats or self.formats


def build_context(
    messages: list[str],
    subject_names: tuple[str, ...] = (),
) -> ProspectContext:
    context = ProspectContext()

    for message in messages:
        if message and not message.startswith("/"):
            context.update(message, subject_names)

    return context
