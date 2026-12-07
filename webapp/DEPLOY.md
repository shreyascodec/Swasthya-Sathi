# Swasthya Sakhi — GPU-free web demo (SS_ENV=cloud_api)

Hosted pieces: Claude Sonnet 5 on Amazon Bedrock (summary), ElevenLabs (voice),
Tavus echo-mode PAL (avatar; ElevenLabs audio is lip-synced via audio echo).
OCR (RapidOCR) runs on CPU; patient answers use the browser's speech recognition.

## Live box (2026-12-07)
- AWS EC2 `swasthya-sakhi`, Ubuntu 24.04, 2 vCPU / 4 GB / 8 GB disk, IP 3.110.41.160
- URL: https://3-110-41-160.nip.io  (Caddy, auto Let's Encrypt; HTTPS needed for the mic)
- Code: `~/swasthya` (git archive of branch `demo-webapp-cloud-apis`), venv `.venv`
- Secrets: `~/swasthya/.env.webapp` (chmod 600, never committed)
- Service: `sudo systemctl restart swasthya` · logs: `journalctl -u swasthya -f`

## Redeploy
    git archive --format=tar.gz -o sakhi_web.tgz HEAD server core stages models config data webapp scripts/run_webapp.py requirements-webapp.txt
    scp -i swasthya-sakhi.pem sakhi_web.tgz ubuntu@3.110.41.160:/tmp/
    ssh -i swasthya-sakhi.pem ubuntu@3.110.41.160 'cd ~/swasthya && tar -xzf /tmp/sakhi_web.tgz && .venv/bin/pip install -q -r requirements-webapp.txt && sudo systemctl restart swasthya'

## Fresh box
    sudo apt-get install -y python3-venv libglib2.0-0 libgl1
    python3 -m venv .venv && .venv/bin/pip install -r requirements-webapp.txt
    .venv/bin/python scripts/run_webapp.py --check     # pings Bedrock + ElevenLabs
    # systemd unit runs scripts/run_webapp.py with SS_HOST=127.0.0.1 SS_PORT=8000; Caddy proxies 443 -> 8000
