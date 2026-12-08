"""``orbital-control``: your command line on the host (plan R1a 7.3, 7.5).

It reads the host service's state through its operator socket and makes every change by a
decision you sign: the host issues the canonical document, ``orbital-control`` parses those
exact bytes, displays every field from them, and signs the same bytes with your key
(``ssh-keygen -Y sign -n orbital-decision@v1``, section 6.4). It runs from a release copy
outside every agent-writable mount (D18).
"""
