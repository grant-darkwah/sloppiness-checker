"""The shapes of keys and tokens that well-known services issue. Each service publishes how its own begin.

Every row is (what to call it, text it can't match without, pattern). That text is looked for first, which is far
quicker on large files. A pattern without a `value` group is certain enough to skip the check for placeholders.
"""

import re

_ROWS = (
    ("AWS access key", ("AKIA", "ASIA"), r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ("GitHub token", ("ghp_", "gho_", "ghu_", "ghs_", "ghr_", "github_pat_"),
     r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{40,})\b"),
    ("Slack token", ("xox",), r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    ("Slack webhook", ("hooks.slack.com",), r"\bhooks\.slack\.com/(?:services|workflows|triggers)/[A-Za-z0-9+/]{30,}"),
    ("Google key", ("AIza",), r"\bAIza[0-9A-Za-z_-]{35}(?![\w-])"),
    ("Google sign-in secret", ("GOCSPX-",), r"\bGOCSPX-[\w-]{28}(?![\w-])"),
    ("AI service key", ("sk-",), r"\bsk-(?:(?:ant|proj|svcacct|or)-[\w-]{20,}|(?=[A-Za-z]*\d)[A-Za-z0-9]{20,}\b)"),
    ("private key", ("PRIVATE KEY",), r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----"),
    ("GitLab token", ("glpat-",), r"\bglpat-[\w-]{20,}"),
    ("Databricks token", ("dapi",), r"\bdapi[0-9a-f]{32}(?:-\d+)?\b"),
    ("dbt Cloud token", ("dbtc_", "dbtu_"), r"\bdbt[cu]_[\w-]{30,}"),
    ("Azure storage key", ("Key=",),
     # The key of Microsoft's local test program is the same for everyone, so it isn't a secret.
     r"\b(?:Account|SharedAccess)Key=(?!Eby8vdM02xNOcqFlq)[A-Za-z0-9+/]{43,86}={1,2}"),
    ("Azure shared link", ("sig=",), r"[?&]sig=[A-Za-z0-9%+/]{40,}(?:=|%3[Dd])?"),
    ("Azure app secret", ("Q~",), r"(?<![\w~.-])[\w~.-]{3}\dQ~[\w~.-]{31,34}(?![\w~.-])"),
    ("signed login token", ("eyJ",), r"(?<![\w-])eyJ[\w-]{10,}\.eyJ[\w-]{10,}\.[\w-]{20,}"),
    ("Stripe key", ("k_live_", "k_test_"), r"\b[rs]k_(?:live|test)_[A-Za-z0-9]{20,}\b"),
    ("Hugging Face token", ("hf_",), r"\bhf_[A-Za-z0-9]{34}\b"),
    ("SendGrid key", ("SG.",), r"\bSG\.[\w-]{22}\.[\w-]{43}(?![\w-])"),
    ("npm token", ("npm_",), r"\bnpm_[A-Za-z0-9]{36}\b"),
    ("PyPI token", ("pypi-",), r"\bpypi-AgE[\w-]{50,}"),
    ("DigitalOcean token", ("_v1_",), r"\bdo[opr]_v1_[0-9a-f]{64}\b"),
    ("Telegram bot token", (":AA",), r"(?<!\d)\d{8,10}:AA[\w-]{33}(?![\w-])"),
    ("PlanetScale password", ("pscale_",), r"\bpscale_(?:pw|tkn|oauth)_[\w.=-]{32,64}"),
    ("Doppler token", ("dp.",), r"\bdp\.(?:pt|st|ct|sa|scim|audit)\.(?:[\w-]{2,35}\.)?[A-Za-z0-9]{40,44}\b"),
    ("Grafana token", ("glsa_",), r"\bglsa_[A-Za-z0-9]{32}_[0-9A-Fa-f]{8}\b"),
    ("Airtable token", ("pat",), r"\bpat[A-Za-z0-9]{14}\.[0-9a-f]{64}\b"),
    ("Postman key", ("PMAK-",), r"\bPMAK-[0-9a-f]{24}-[0-9a-f]{34}\b"),
    ("New Relic key", ("NRAK-",), r"\bNRAK-[A-Z0-9]{27}\b"),
    ("Linear key", ("lin_api_",), r"\blin_api_[A-Za-z0-9]{40}\b"),
    ("Vault token", ("hvs.", "hvb."), r"\bhv[sb]\.[\w-]{24,}"),
    ("Docker Hub token", ("dckr_pat_",), r"\bdckr_pat_[\w-]{27,}"),
    ("Notion token", ("ntn_",), r"\bntn_[A-Za-z0-9]{40,}\b"),
    ("Supabase key", ("sb_secret_",), r"\bsb_secret_[\w-]{20,}"),
    ("Discord webhook", ("/api/webhooks/",), r"\bdiscord(?:app)?\.com/api/webhooks/\d{17,20}/[\w-]{60,}"),
    ("login token", ("uthorization",),
     r"(?i:authorization)['\"]?\]?\s{0,9}[:=,]\s{0,9}[bfr]?['\"]?(?:Bearer|Token|Basic)\s+(?P<value>(?=[^\s'\"]*\d)[^\s'\"]{16,})"),
    ("password in a login", ("auth=", "auth =", "Auth(", ".login("),
     r"(?:\bauth\s?=\s?\(|\bHTTP(?:Basic|Digest)Auth\(|\.login\()\s{0,40}['\"][^'\"\n]{1,80}['\"]\s?,\s{0,40}"
     r"(?P<quote>['\"])(?P<value>(?:(?!(?P=quote))[^\n]){6,}?)(?P=quote)"),
    ("password in a command",
     ("curl", "mysql", "sshpass", "login", "sqlcmd", "airflow users", "requirepass", "configure set"),
     r"(?:\bcurl\b[^\n]{0,200}?\s(?:-u|--user)[ =]?['\"]?[^\s:'\"]{1,60}:"
     r"|\bmysql(?:dump|admin)?\b[^\n]{0,200}?\s-p['\"]?"
     r"|\bsshpass\s+-p\s?['\"]?|\b(?:docker|podman)\s+login\b[^\n]{0,200}?\s-p\s?['\"]?"
     r"|\bsqlcmd\b[^\n]{0,200}?\s-P\s?['\"]?|\bairflow\s+users\s+create\b[^\n]{0,200}?\s-p\s?['\"]?"
     r"|--?requirepass\s+|\bconfigure\s+set\s+aws_secret_access_key\s+)(?P<value>[^\s'\"]{6,})"),
    ("password in a URL", ("://",), r"\b[a-z][a-z0-9+]{0,20}://[^\s:/@'\"]{0,100}:(?P<value>[^\s@'\"/]{3,})@"),
)  # fmt: skip
SECRET_PATTERNS = {kind: re.compile(pattern) for kind, _, pattern in _ROWS}
MARKERS = {kind: markers for kind, markers, _ in _ROWS}
