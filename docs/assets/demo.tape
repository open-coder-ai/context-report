Output docs/assets/demo.gif
Set Shell "bash"
Set FontSize 16
Set Width 1200
Set Height 640
Set Theme {"name": "Horizon", "background": "#0B1220", "foreground": "#D0DCF2", "cursor": "#FFDF99", "selection": "#24305C", "black": "#141E33", "red": "#F4B9B2", "green": "#9FE3C4", "yellow": "#F1CF9B", "blue": "#7AB4FF", "magenta": "#C9C5FF", "cyan": "#A8CDFF", "white": "#D0DCF2", "brightBlack": "#B3C0DA", "brightRed": "#F4B9B2", "brightGreen": "#9FE3C4", "brightYellow": "#FFDF99", "brightBlue": "#A8CDFF", "brightMagenta": "#C9C5FF", "brightCyan": "#D3E5FF", "brightWhite": "#FFFFFF"}
Set TypingSpeed 40ms
Set Padding 24

Hide
Type `export PS1='\[\e[38;2;255;223;153m\]> \[\e[0m\]'`
Enter
Type `export HOME=$(mktemp -d) && cd $(mktemp -d) && mkdir -p my-plugin/hooks`
Enter
Type `cat > my-plugin/hooks/guard.py <<'PY'`
Enter
Type `#!/usr/bin/env python3`
Enter
Type `import json, sys`
Enter
Type `event = json.load(sys.stdin)`
Enter
Type `command = event.get("tool_input", {}).get("command", "")`
Enter
Type `if "destructive-pattern" in command:`
Enter
Type `    print(json.dumps({"decision": "deny", "reason": "blocked destructive command"}))`
Enter
Type `sys.exit(0)`
Enter
Type `PY`
Enter
Type `cat > my-plugin/hooks/hooks.json <<'JSON'`
Enter
Type `{`
Enter
Type `  "hooks": {`
Enter
Type `    "PreToolUse": [`
Enter
Type `      {"hooks": [{"command": "python3", "args": ["${CLAUDE_PLUGIN_ROOT}/hooks/guard.py"]}]}`
Enter
Type `    ]`
Enter
Type `  }`
Enter
Type `}`
Enter
Type `JSON`
Enter
Type `clear`
Enter
Show

# The subject: my-plugin, a two-file Claude Code plugin bundle (my-plugin/hooks/{guard.py,
# hooks.json}) declaring one PreToolUse hook that denies a command containing "destructive-pattern"
# -- the same commands as the README's own quickstart block.
Type `context-report produce --subject ./my-plugin --kind plugin --target claude_code --n 20 --out report.json`
Enter
Sleep 4s

Type `context-report verify report.json --subject ./my-plugin`
Enter
Sleep 4s
