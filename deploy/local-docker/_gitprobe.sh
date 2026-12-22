#!/usr/bin/env bash
cd /b/apps/erpnext || exit 1
echo "HEAD=$(git rev-parse --short HEAD 2>&1)"
echo "remotes: $(git remote)"
echo "--- status ---"; git status --porcelain=v1 2>&1 | head -20
echo "--- log ---"; git log --oneline -3 2>&1
echo "--- checkout test ---"; git checkout --detach 8e10a348daaa93853de8c36dc55ec789a440c219 2>&1 | head -30