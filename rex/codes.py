"""What an approval code looks like. Only rex/approve.py makes one. The router knows only its
shape, so that a code typed in the box is never read again as words, and it never imports
rex/approve.py, which can start an approval."""
CODE_LETTERS = "BCDFGHJKMNPQRTVWXZ"    # no vowels, so a code is never a word. No L, S or Y,
                                        # which look like other characters
CODE_LENGTH = 4
