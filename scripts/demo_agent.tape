# Run through `scripts/demo.sh agent`. The waits for the model are cut.
Output docs/media/mcp.gif

Set Shell bash
Set FontFamily "JetBrains Mono"
Set FontSize 16
Set Width 1120
Set Height 540
Set Padding 24
Set Theme "Catppuccin Mocha"
Set TypingSpeed 45ms
Set Framerate 20
Set WaitTimeout 45s

Hide
Type "clear; .venv/bin/python scripts/agent_demo.py $DEMO_DATA; clear"
Enter
Sleep 2s
Show

Type "I need 5,000 EUR in cash. What should I sell? Two or three lines."
Sleep 400ms
Enter
Sleep 1200ms
Hide
Wait+Line /^❯$/
Show
Sleep 8s

Type "I'll wait. But I just bought 5.25 units of small for 498.75 EUR: record it."
Sleep 400ms
Enter
Sleep 1200ms
Hide
Wait+Line /^❯$/
Show
Sleep 6s

Type "yes"
Sleep 400ms
Enter
Sleep 1200ms
Hide
Wait+Line /^❯$/
Show
Sleep 5s
