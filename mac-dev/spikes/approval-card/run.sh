#!/bin/bash
# Build and show the approval card once: ./run.sh [spec.json] [lifetime seconds] [tuck-after seconds]
# Prints what happened ("shown", "tucked:pushed", "tucked:auto") and the choice ("send", "edit", "later",
# "dismissed") or "timeout". Nothing is sent: it's a spike.
set -e
cd "$(dirname "$0")"
OUT="${TMPDIR:-/tmp}/approval-card"
[ "$OUT" -nt ApprovalCard.swift ] || swiftc -O -o "$OUT" ApprovalCard.swift
"$OUT" "${1:-corvane.json}" "${2:-150}" "${3:-30}"
