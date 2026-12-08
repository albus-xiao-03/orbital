"""ORBITAL's launcher, ``orbital-launcher``: the enforcement point in the operator-only launch
sandbox and the only thing that starts Claude Code (plan R1a section 5.7, OD-13).

It serves the host service's ``/l1/`` link under the launcher key, keeps its own record of
every command, dispatch, gate event and admission, keeps a time bound of the host's clock
(D29), and checks your signed decision bytes itself before anything acts on them (section
6.4). Nothing in an agent sandbox imports it.
"""
