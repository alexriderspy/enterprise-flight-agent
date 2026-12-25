#!/bin/sh
# runs the big day inside the cluster and kills one API server while it is busy
K="kubectl -n flights"
$K set env deploy/api MODEL=scripted
$K rollout status deploy/api --timeout=90s | tail -1
$K delete pod bigday --ignore-not-found
$K run bigday --image=flight-agent:1.0.0 --restart=Never --overrides='{"spec":{"containers":[{"name":"bigday","image":"flight-agent:1.0.0","command":["python","-m","evals.big_day"],"env":[{"name":"APP_URL","value":"http://api:8000"},{"name":"DATABASE_URL","valueFrom":{"secretKeyRef":{"name":"database","key":"url"}}}]}]}}'
killed=""
for i in $(seq 90); do
  last=$($K logs bigday --tail=1 2>/dev/null)
  if [ -z "$killed" ] && echo "$last" | grep -qE "'done': ([2-9][0-9]|[0-9]{3})"; then
    killed=$($K get pods -l app=api -o name | head -1)
    echo "killing $killed at $last"
    $K delete "$killed" --grace-period=0 --force
  fi
  $K get pod bigday --no-headers | grep -qE "Completed|Error" && break
  sleep 2
done
$K logs bigday
$K get pods -l app=api
$K set env deploy/api MODEL-
