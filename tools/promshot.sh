#!/bin/bash
# promshot.sh <out.png> <range e.g. 15m> <expr1> [expr2 ...]  -> Prometheus graph tab, one panel per expr
out=$1; range=$2; shift 2; qs=""; i=0
for e in "$@"; do enc=$(python3 -c 'import sys,urllib.parse;print(urllib.parse.quote(sys.argv[1],safe=""))' "$e")
  qs+="&g$i.expr=$enc&g$i.tab=graph&g$i.range_input=$range&g$i.show_tree=0"; i=$((i+1)); done
node "$(dirname $0)/shot.js" "$out" "http://localhost:9090/query?${qs:1}" 5000 1500 $((890*i+60))
