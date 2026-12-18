"""Keyword search over FAQs.

Deliberately simple and explainable: words are lower-cased, stop words are
dropped, endings are trimmed ("sessions" -> "session"), and a few synonyms map
everyday words onto the words the FAQs use. An FAQ is only returned when at
least one query word is in its question, and it either covers at least half of
the query's meaningful words or the query contains every meaningful word of
its question. Otherwise we return nothing rather than a near miss.
"""
import math
import re

STOP_WORDS = set(
    """a an the is are was were be been am do does did i me my we our us you your he she
    his her they them their it its this that these those can could would should will shall
    may might must how what when where who whom why which to of for in on at by from with
    about as and or but if so not no any there here get got have has had please tell know
    want need just also than then into out up down over again much many some more most
    let lets hi hello hey okay ok kindly back
    son daughter kid kids child children teen teenager mom dad mother father""".split()
)

# Everyday word -> the word the FAQs use (applied after stemming).
SYNONYMS = {
    "money": "refund", "reimburs": "refund",
    "holiday": "break", "vacation": "break", "christma": "break", "winter": "break",
    "duration": "long", "length": "long", "minut": "long",
    "program": "programme", "cours": "programme",
    "fee": "payment", "pay": "payment", "cost": "payment", "price": "payment", "emi": "instalment",
    "instal": "instalment",
    "move": "reschedul", "postpon": "reschedul", "shift": "reschedul",
    "brother": "sibling", "sister": "sibling",
    "privacy": "data", "safe": "protect", "secur": "protect",
    "college": "university", "admission": "university",
    "timing": "hour", "absent": "miss",
}


def stem(word):
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3 and not word.endswith("ss"):
            word = word[: -len(suffix)]
            break
    if word.endswith("e") and len(word) > 3:
        word = word[:-1]
    return word


def terms(text):
    words = re.findall(r"[a-z0-9]+", text.lower())
    out = set()
    for word in words:
        if word in STOP_WORDS:
            continue
        stemmed = stem(word)
        out.add(SYNONYMS.get(stemmed, stemmed))
    return out


def search(faqs, query, limit=3):
    query_terms = terms(query)
    if not query_terms:
        return []
    indexed = [(faq, terms(faq["question"]), terms(faq["answer"])) for faq in faqs]
    # Rarer words count for more (inverse document frequency).
    def weight(term):
        hits = sum(1 for _, q, a in indexed if term in q or term in a)
        return math.log((len(indexed) + 1) / (hits + 1)) + 1

    scored = []
    for faq, question_terms, answer_terms in indexed:
        in_question = query_terms & question_terms
        covered = query_terms & (question_terms | answer_terms)
        whole_question = len(question_terms) >= 2 and question_terms <= query_terms
        if not in_question or (len(covered) * 2 < len(query_terms) and not whole_question):
            continue
        score = sum(2 * weight(t) for t in in_question) + sum(weight(t) for t in covered - in_question)
        scored.append((score, faq))
    scored.sort(key=lambda item: (-item[0], item[1]["faq_id"]))
    if not scored:
        return []
    best = scored[0][0]
    return [faq for score, faq in scored if score >= best / 2][:limit]
