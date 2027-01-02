"""Read a shell command into the simple commands that run, without the text in quotes, heredocs
and comments.
"""

import re

TOKEN = re.compile(
    r"""
    (?P<heredoc><<-?[ \t]*(?:'(?P<t1>[^'\n]+)'|"(?P<t2>[^"\n]+)"|\\?(?P<t3>[\w.-]+)))
  | (?P<herestring><<<)
  | (?P<math>\$\(\(.*?\)\))
  | (?P<sub>\$\(|[<>]\()
  | (?P<redirect>(?:\d+|&)?(?:>>|>\||>&|<>|<&|<|>))
  | (?P<comment>\#[^\n]*)
  | (?P<space>[ \t]+|\\\n)
  | (?P<escape>\\.)
  | (?P<quoted>\$'(?:\\.|[^'\\])*'|'[^']*')
  | (?P<double>\$?")
  | (?P<tick>`)
  | (?P<var>\$\{(?:\{[^}]*\}|[^}])*\}|\$\w+|\$[@*\#?$!-])
  | (?P<glob>[*?\[])
  | (?P<newline>\n)
  | (?P<end>[;&|]+)
  | (?P<open>\()
  | (?P<close>\))
  | (?P<plain>[^\s\\'"`$*?\[;&|()<>]+|.)
""",
    re.VERBOSE | re.DOTALL,
)
BORDERS = ("newline", "end", "open", "close")
INNER = re.compile(
    r"(?P<double>\")|(?P<escape>\\.)|(?P<math>\$\(\(.*?\)\))|(?P<sub>\$\()"
    r"|(?P<tick>`)"
    r"|(?P<var>\$\{(?:\{[^}]*\}|[^}])*\}|\$\w+|\$[@*#?$!-])|(?P<text>[^\"\\$`]+|.)",
    re.DOTALL,
)


class Line:
    """The words of the simple command that is being read."""

    def __init__(self):
        self.words, self.word, self.skip = [], None, False

    def end_word(self):
        """Keep the word, unless it is the file of a redirection."""
        if self.word is not None:
            if not self.skip:
                self.words.append(self.word)
            self.word, self.skip = None, False

    def take(self):
        """Return the words of the finished command and start a new one."""
        self.end_word()
        words, self.words, self.skip = self.words, [], False
        return words


class Reader:
    """Walks once over a command and collects `steps`: a simple command, or an opened or
    closed group.
    """

    def __init__(self, text):
        self.text, self.at, self.steps, self.bodies = text, 0, [], []

    def token(self, line):
        """Return the kind and text of the next sign and step over it."""
        found = TOKEN.match(self.text, self.at)
        kind, said = found.lastgroup, found[0]
        tag = found["t1"] or found["t2"] or found["t3"]
        if tag:
            kind = "heredoc"
            self.bodies.append((tag, said.startswith("<<-")))
        elif kind == "comment" and line.word is not None:
            kind, said = "plain", "#"
        self.at += len(said)
        return kind, said

    def group(self, stop=""):
        """Read simple commands up to the closing sign and return those of this level."""
        own, line = [], Line()
        while self.at < len(self.text):
            kind, said = self.token(line)
            if kind == stop or kind in BORDERS:
                self.finish(line, own)
                if kind == stop:
                    return own
                self.border(kind, said)
            elif kind in ("space", "comment", "redirect", "herestring", "heredoc"):
                line.end_word()
                line.skip = line.skip or kind in ("redirect", "herestring")
            else:
                line.word = (line.word or []) + self.parts(kind, said)
        self.finish(line, own)
        return own

    def finish(self, line, own):
        """Add the finished command, if it has words, to the steps and to its level."""
        words = line.take()
        if words:
            self.steps.append(words)
            own.append(words)

    def border(self, kind, said):
        """Note a group or an `||`, or jump over the heredocs that start on this line."""
        if kind in ("open", "close"):
            self.steps.append(kind)
        if said == "||":
            self.steps.append("or")
        if kind == "newline":
            for tag, tabs in self.bodies:
                indent = r"[ \t]*" if tabs else ""
                end = re.compile(f"^{indent}{re.escape(tag)}$", re.MULTILINE).search(
                    self.text, self.at
                )
                self.at = end.end() if end else len(self.text)
            self.bodies = []

    def parts(self, kind, said):
        """Return one piece of a word as pairs of kind and text."""
        if kind == "double":
            return self.double()
        if kind in ("sub", "tick"):
            self.steps.append("open")
            inner = self.group("close" if kind == "sub" else "tick")
            self.steps.append("close")
            return [("sub", inner)]
        if kind == "quoted":
            return [("text", said.lstrip("$")[1:-1])]
        if kind == "escape":
            return [("text", said[1])]
        return [({"math": "text", "text": "text"}.get(kind, kind), said)]

    def double(self):
        """Return the pieces of a text in double quotes, where only variables and commands count."""
        pieces = [("text", "")]
        while self.at < len(self.text):
            found = INNER.match(self.text, self.at)
            self.at = found.end()
            if found.lastgroup == "double":
                break
            pieces += self.parts(found.lastgroup, found[0])
        return pieces


def flat(word):
    """Return a word as text, with unknown pieces left out."""
    return "".join(text for kind, text in word if isinstance(text, str))


def steps(text):
    """Return the simple commands in their order, with "open" and "close" for groups and "or"
    for `||`.
    """
    reader = Reader(text)
    reader.group()
    return reader.steps
