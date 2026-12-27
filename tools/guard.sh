#!/bin/bash
# bash tools/guard.sh LIMIT_MB LIMIT_S command...     Mac or Linux
# Runs a command and stops it, with everything it started, if it takes more memory or time than allowed. Prints the exit code, the time and the
# highest memory. Eight processes of 2 GB each are enough to bring down a computer with 16 GB: measure one job first, then start several.
limit=$1; seconds=$2; shift 2
tree() { ps -Ao pid,ppid,rss | awk -v m="$job" '{r[$1]=$3;p[$1]=$2} END{for(i in r){j=i;while(j>1&&j!=m)j=p[j];if(j==m){s+=r[i];l=l" "i}}printf "%d%s",s/1024,l}'; }
"$@" & job=$!
start=$SECONDS; top=0
while kill -0 "$job" 2>/dev/null; do
  set -- $(tree); mb=$1; shift
  [ "$mb" -gt "$top" ] && top=$mb
  if [ "$mb" -gt "$limit" ] || [ $((SECONDS - start)) -gt "$seconds" ]; then echo "guard: stopped at $mb MB after $((SECONDS - start)) s"; kill "$@" 2>/dev/null; break; fi
  sleep 1
done
wait "$job"; code=$?
echo "exit $code after $((SECONDS - start)) s, at most $top MB"
exit $code
