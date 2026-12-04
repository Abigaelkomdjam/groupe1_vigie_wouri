#!/usr/bin/env sh
set -u

cd "$(dirname "$0")/.." || exit 1
python="${VIGIE_PYTHON:-.venv/bin/python}"
export VIGIE_ALERTE="${VIGIE_ALERTE:-livraison/alertes.log}"

etat=0
"$python" -m vigie || etat=$?
"$python" -m vigie.exploitation sauvegarde || etat=1
if [ "$etat" -eq 0 ]; then
    "$python" -m vigie.exploitation purge --appliquer || etat=1
fi
if [ "$etat" -ne 0 ]; then
    message="$(date -Is) Vigie Wouri : échec. Consulter le journal de la Vigie."
    printf '%s\n' "$message" >&2
    logger -p user.err -t vigie-wouri "$message"
fi
exit "$etat"
