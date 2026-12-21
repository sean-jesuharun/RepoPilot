"""Allow ``python -m repopilot``: same as the ``repopilot`` command.

Useful where the pip-generated ``repopilot.exe`` launcher is blocked, e.g. by a Windows
Application Control policy (seen on the development machine: Code Integrity event 3077).
"""

from repopilot.cli import main

main(prog_name="repopilot")
