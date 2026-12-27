# Interroger PATRICK depuis un assistant (serveur MCP)

MCP est le protocole par lequel un assistant (Claude Desktop, Claude Code…) appelle des outils installés sur le PC. `patrick mcp` lui en donne
une quinzaine, tous en lecture seule : entraînements et essais, analyse d'un run, hypothèses, journal des prédictions, dérive, garde-fous, courbe
du VIX, prix d'une option, comptes d'une société à une date, dictionnaire.

## Installer

1. `pip install -e ".[mcp]"` depuis `patrick/` ;
2. ouvrir l'application (ou `patrick serve`) : le serveur MCP lui pose les questions, il ne lit pas la base lui-même ;
3. déclarer la commande dans l'assistant, avec le Python de l'environnement de PATRICK :

```json
{"mcpServers": {"patrick": {"command": "C:\\chemin\\vers\\python.exe", "args": ["-m", "patrick.cli", "mcp"]}}}
```

Autre port que 8000 : ajouter `"env": {"PATRICK_URL": "http://127.0.0.1:8123"}`.

## Ce qui n'en sort jamais

Patrimoine, fonds, risque du portefeuille, décisions personnelles et réglages ne sont lus par aucun outil, et aucun réglage ne les ajoute. Tout ce
que lit un assistant part chez son fournisseur. Les outils n'écrivent rien et ne lancent aucun entraînement.
