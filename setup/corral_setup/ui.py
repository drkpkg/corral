"""
Talking to the operator. Interactive by default. `--answers FILE` (JSON) answers instead, for
the lab and for repeatable installs: a question with no answer stops setup rather than
guessing. Secrets never come from the answers file: they come from the environment variables
named in SECRETS, or from a prompt.
"""

import getpass
import json
import os
import sys

SECRETS = {"admin_password": "CORRAL_SETUP_ADMIN_PASSWORD"}


class Abort(Exception):
    pass


class Console:
    def __init__(self, answers_file: str | None = None, assume_yes: bool = False):
        self.answers = {}
        if answers_file:
            with open(answers_file) as handle:
                self.answers = json.load(handle)
            leaked = sorted(set(self.answers) & set(SECRETS))
            if leaked:
                raise Abort(f"secrets do not belong in the answers file: {', '.join(leaked)}; "
                            f"use {', '.join(SECRETS[k] for k in leaked)}")
        self.interactive = answers_file is None and sys.stdin.isatty()
        self.assume_yes = assume_yes

    def say(self, text: str = "") -> None:
        print(text, flush=True)

    def warn(self, text: str) -> None:
        print(f"  ! {text}", flush=True)

    def ask(self, key: str, question: str, default=None):
        if key in self.answers:
            return self.answers[key]
        if not self.interactive:
            if default is not None:
                return default
            raise Abort(f"no answer for {key!r} ({question})")
        suffix = f" [{default}]" if default is not None else ""
        reply = input(f"? {question}{suffix}: ").strip()
        return reply or default

    def secret(self, key: str, question: str) -> str:
        value = os.environ.get(SECRETS[key])
        if value:
            return value
        if not self.interactive:
            raise Abort(f"set {SECRETS[key]} ({question})")
        while True:
            first = getpass.getpass(f"? {question}: ")
            if len(first) < 12:
                self.warn("at least 12 characters")
                continue
            if getpass.getpass("? again: ") == first:
                return first
            self.warn("they do not match")

    def confirm(self, key: str, question: str, default: bool = False) -> bool:
        if key in self.answers:
            return bool(self.answers[key])
        if self.assume_yes:
            return True
        if not self.interactive:
            raise Abort(f"no answer for {key!r} ({question})")
        reply = input(f"? {question} [{'Y/n' if default else 'y/N'}]: ").strip().lower()
        return default if not reply else reply in ("y", "yes", "s", "si", "sí")
