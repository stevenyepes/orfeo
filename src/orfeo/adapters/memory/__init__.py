"""What Orfeo keeps of its plans to learn from (D-230): `memory.db` in XDG data, through
the standard library's SQLite. The daemon and `orfeo run` both write it, so every call
opens its own connection and changes it in one transaction.
"""
