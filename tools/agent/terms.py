"""Curriculum question -> terms Gutendex can match.

The API's `/discover` passes `q` through to Gutendex on two fronts, `search=`
(author and title) and `topic=` (subject and shelf). Both AND every word they
are given, so a whole question matches nothing at all — and "nothing at all"
is indistinguishable, from the agent's side, from Project Gutenberg not having
the material. `probes` builds the ladder to try after that zero.

Pure and offline: the ranking heuristic is word length standing in for rarity,
because there is no corpus statistic here to do better with.
"""
from __future__ import annotations

import re

#: Each rung costs a request to `/discover`, which costs two to Gutendex.
MAX_PROBES = 4

#: Below this a lone content word carries no signal ("ou", "an").
MIN_WORD = 3

_TOKEN = re.compile(r"[^\W\d_][\w'’\-]*", re.UNICODE)

# Function words and interrogatives in the three languages the curriculum asks
# in. Deliberately generous with verbs of being and having: "o que é ser
# virtuoso" should probe `virtuoso`, not `ser`.
_STOPWORDS = frozenset("""
o a os as um uma uns umas de do da dos das em no na nos nas por para pelo pela
com sem sobre entre e ou mas que quê qual quais quem como quando onde porque
é ser são foi era eram ao à aos às se sua seu suas seus isso isto aquilo
esse essa este esta segundo mais menos muito tudo nada não sim meu minha
lhe há tem ter faz fazer também já ainda só

the a an of in on at to for from by with without about between and or but
what which who whom whose how when where why is are was were be being been
do does did can could should would according mean means meaning it its
this that these those i you he she they we my your his her their our
not more less most all any some there here into than then so if

el la los las de del en por para con sin sobre entre y o pero que qué
cuál cuáles quién cómo cuándo dónde porque es son ser era fue al se su sus
esto eso esta este según más menos todo nada no sí hay tiene tener hacer
""".split())


def _is_proper(token: str) -> bool:
    return token[:1].isupper() and token.lower() not in _STOPWORDS


def probes(question: str) -> list[str]:
    """Terms to try, most specific first, once `question` itself found nothing.

    Proper-noun runs lead — a name is the strongest thing a question carries,
    and adjacent capitalised words stay together because "Marcus Aurelius" is
    a better query than either half. Content words follow, longest first. The
    question itself is never returned: the caller has already asked it.
    """
    tokens = _TOKEN.findall(question)
    if not tokens:
        return []

    runs: list[list[str]] = []
    content: list[str] = []
    in_proper: set[int] = set()
    for index, token in enumerate(tokens):
        if _is_proper(token):
            if runs and index - 1 in in_proper:
                runs[-1].append(token)
            else:
                runs.append([token])
            in_proper.add(index)
        elif token.lower() not in _STOPWORDS and len(token) >= MIN_WORD:
            content.append(token)

    ladder = [" ".join(run) for run in
              sorted(runs, key=lambda r: (-len(r), -len(" ".join(r))))]
    ladder += sorted(content, key=lambda w: -len(w))

    asked = " ".join(tokens).lower()
    seen: set[str] = set()
    kept: list[str] = []
    for term in ladder:
        folded = term.lower()
        if folded == asked or folded in seen:
            continue
        seen.add(folded)
        kept.append(term)
    return kept[:MAX_PROBES]
