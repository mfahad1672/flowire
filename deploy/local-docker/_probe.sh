#!/usr/bin/env bash
for b in bench curl python3 node git uv; do printf "%s -> " "$b"; command -v "$b" || echo MISSING; done
echo "PATH=$PATH"
echo "--- pyenv versions ---"; ls /home/frappe/.pyenv/versions 2>&1
echo "--- nvm node ---"; ls /home/frappe/.nvm/versions/node 2>&1
echo "--- versions ---"; python3 -V 2>&1; node -v 2>&1; bench --version 2>&1