# Backups

Every night at 4 AM Central, shack saves a copy of everything that can't be downloaded again
to a USB drive. If the laptop was off at 4, it runs soon after the next start.

| Saved | Not saved, because it can be downloaded again |
|---|---|
| Gym Journal accounts and workouts | AI models (their names are saved) |
| Bar Stock Check database | Docker images |
| Zombie Defense leaderboard and player list | |
| Open WebUI accounts and chats | The ZombieDefense and GymJournal code (on GitHub) |
| This folder, including `.env` and `barstock.env` | Open WebUI's cache |
| Ubuntu settings (`/etc`) and SSH keys | |

It keeps the last 14 daily backups, plus one per month for 6 months. The apps stay up while it runs.

**The backups contain passwords and keys and are not encrypted. Treat the USB drive like a house key.**

## Set up (once)

Plug in the USB drive and find its name. It is the one with `usb` in the TRAN column:

    lsblk -o NAME,SIZE,TRAN,MODEL

Then, if it is called `sda`. **This erases the drive:**

    cd ~/homelab
    sudo backup/setup.sh /dev/sda

Leave the drive plugged in.

## Everyday commands

    sudo systemctl start shack-backup            # back up now
    journalctl -u shack-backup -n 30             # what happened last time
    systemctl list-timers shack-backup.timer     # when the next one is
    sudo ls -lh /mnt/shack-backup/daily          # the backups themselves

Each login also shows how old the last good backup is, and warns after 2 days without one.

## Put one app's data back

    cd ~/homelab
    sudo backup/restore.sh gymjournal            # or barstock, zombie-scores, open-webui

This uses the newest complete backup. Add a file path at the end to use an older one. The data it
replaces is kept in `/var/lib/shack-backup`, so a mistaken restore can be undone.

## Rebuild on a new drive or laptop

1. Install Ubuntu, the NVIDIA driver, Docker and the NVIDIA container toolkit as before.
2. Plug in the USB drive and unpack the newest backup:

       sudo mkdir -p /mnt/shack-backup /tmp/old && sudo chmod 700 /tmp/old
       sudo mount LABEL=shack-backup /mnt/shack-backup
       sudo ls /mnt/shack-backup/daily
       sudo tar -C /tmp/old --strip-components=1 -xzf /mnt/shack-backup/daily/NEWEST.tar.gz

3. Put the homelab folder back, and download the other two projects:

       sudo cp -a /tmp/old/homelab ~/ && sudo chown -R $USER: ~/homelab
       cd ~
       git clone https://github.com/williamlrosenbaum/GymJournal.git
       git clone https://github.com/williamlrosenbaum/ZombieDefense.git

4. Restore the data, start everything, and download the AI models on the saved list:

       cd ~/homelab
       sudo apt install -y rsync
       for app in gymjournal barstock zombie-scores open-webui; do sudo backup/restore.sh $app; done
       docker compose up -d --build
       sudo cat /tmp/old/info/ollama-models.txt
       docker compose exec ollama ollama pull MODEL_NAME

5. Turn backups back on with `sudo backup/setup.sh`, with no drive name, so nothing is erased.
   Then delete the unpacked copy, which contains secrets: `sudo rm -rf /tmp/old`

Old Ubuntu settings are in `/tmp/old/etc` to copy from by hand. Don't copy that folder over the new
one whole.
