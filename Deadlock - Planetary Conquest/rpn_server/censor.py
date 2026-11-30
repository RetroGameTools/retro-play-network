"""A basic obscene-word filter for callsigns and game names (Retro Play Network).

Words come from wordlist.txt beside this file, plus any files named in RPN_WORDLIST (comma-separated), so operators
can extend it. One entry per line; "#" starts a comment.
- `word`  matches a whole word only, so innocent words that merely contain it pass ("class", "Scunthorpe").
- `*word` also matches inside longer words; use it only for roots that never occur innocently.

What it sees through, case-insensitively:
- common letter-for-digit/symbol swaps (0->o, 1->i, 3->e, 4->a, 5->s, 7->t, @->a, $->s, !->i);
- stretched letters ("fuuuuck");
- a word broken up with spaces or punctuation into short pieces ("f u c k", "f.u.c.k", "fu-ck"). Only pieces of one
  or two letters are joined, so ordinary phrases such as "Bob's hit list" are left alone."""
import os
import re

_SWAPS = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s", "!": "i",
                        "|": "i", "+": "t"})
_LETTERS = re.compile(r"[a-z]+")
_RUN3 = re.compile(r"(.)\1{2,}")
DEFAULT_LIST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "wordlist.txt")
BUILTIN_WORDLIST = None                          # (the single-file build puts wordlist.txt's text here)


def _variants(token):
    """The token, with runs of 3+ letters squeezed to one and to two ("fuuuck" -> "fuck", "assss" -> "ass")."""
    return {token, _RUN3.sub(r"\1", token), _RUN3.sub(r"\1\1", token)}


class Censor:
    def __init__(self, paths=None):
        self.whole, self.inside = set(), set()
        if os.path.isfile(DEFAULT_LIST):
            self.load(DEFAULT_LIST)
        elif BUILTIN_WORDLIST is not None:
            self.load_text(BUILTIN_WORDLIST)
        for path in paths or []:
            self.load(path)

    def load(self, path):
        with open(path, encoding="utf-8") as f:
            self.load_text(f.read())

    def load_text(self, text):
        for line in text.splitlines():
            word = line.split("#", 1)[0].strip().lower()
            if not word:
                continue
            if word.startswith("*"):
                if word[1:].isalpha():
                    self.inside.add(word[1:])
            elif word.isalpha():
                self.whole.add(word)

    def _bad_token(self, token):
        for v in _variants(token):
            if v in self.whole or any(root in v for root in self.inside):
                return True
        return False

    def is_clean(self, text):
        tokens = _LETTERS.findall(text.lower().translate(_SWAPS))
        if any(self._bad_token(t) for t in tokens):
            return False
        for i in range(len(tokens)):                     # pieces of 1-2 letters, joined: "f u c k", "fu ck"
            if len(tokens[i]) > 2:
                continue
            joined = tokens[i]
            for j in range(i + 1, min(len(tokens), i + 12)):
                if len(tokens[j]) > 2:
                    break
                joined += tokens[j]
                if self._bad_token(joined):
                    return False
        return True

