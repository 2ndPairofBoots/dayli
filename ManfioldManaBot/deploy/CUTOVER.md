# ManaBot free cutover (Oracle Always Free)

## Already done on this laptop
- SSH key: `~\.ssh\id_ed25519` (public key is on your clipboard)
- Deploy scripts: `pack-and-upload.ps1`, `bootstrap-oracle.sh`, `manabot.service`
- Background watcher: `watch-and-deploy.ps1` (polls `deploy\vm_ip.txt`)

## Your part (Oracle will not let a bot finish this)
1. Complete the signup tab: https://signup.cloud.oracle.com/ (name, email verify, card for ID only).
2. Console → Compute → Create instance:
   - Shape: **VM.Standard.A1.Flex** (Always Free), 1 OCPU / 6 GB
   - Image: Ubuntu 22.04 or 24.04
   - SSH keys: paste clipboard (`ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIN1YuUbMYh7bNWu4A0/KQ2nZYZ2F5+b8Me7QS1jKZSLT manabot-oracle`)
   - Firewall: **SSH 22** only (do not open 8787)
3. Copy the public IP into `deploy\vm_ip.txt` as a single line.

## What happens next (automatic)
Watcher SSHs in → stops local manabot → uploads `.env` + DB + code → systemd → tunnels http://127.0.0.1:8787/
