# Threat model

## What is protected

The person's files, passwords and conversations; the camera and microphone; the integrity of the system and of its updates.

## Against whom

| Threat | What stands against it | What remains |
|---|---|---|
| Somebody on the same network | Incoming connections refused; nothing listens by default; redirects and source routes ignored | Quick Share listens while a sharing is open: everything is encrypted with a key from the QR code, the digits die after 24 guesses. The page itself comes without HTTPS, so somebody who controls the network could change it |
| Somebody who changes data on the way | apt's signatures; HTTPS | A stolen signing key: see [incident response](ASHREF_INCIDENT_RESPONSE.md) |
| A hostile web page | Brave's and WebKit's sandboxes; daily security updates | Holes nobody knows yet |
| A hostile file | Parsers from Debian with its updates; archives can't write outside their folder | Applications from Debian open it with your rights |
| A hostile program you started | Can't read other programs' memory, can't become root without your password | **It can read and change your files, see the screen and type.** Only a sandbox limits that |
| A hostile program in a sandbox (Flatpak, `ashref-sandbox`, an application with limits) | Sees none of your files that it wasn't given, and nothing of the desktop: no picture of the screen, no clipboard while another window is in use, no typing (`ashref-fence`) | What was copied can be read by the window in use, so also by one that opens and becomes it. An application with limits that uses the old X11 display sees other X11 programs; `ashref-sandbox`, extensions and trials with the internet are kept from it by the kernel (Landlock, Linux 6.12). An application with limits can't change what starts by itself in `.config`, but it can put `.local` aside and make a new one. Holes in the kernel |
| Somebody who guesses passwords | A pause of 5 minutes after 6 wrong ones; well-known passwords can't be chosen; the desktop tells the person of wrong ones typed while they were away | Without encryption the drive itself asks for no password |
| Somebody at the open session | The password is asked at the start, after the lid was closed, after sleep and when the screen went off; no switch turns that off | Until the screen goes off, whoever sits down first has the session |
| A thief of the computer | LUKS2, if it was chosen when installing | Without it the drive can be read elsewhere |
| Somebody with the switched-off computer for an hour | Secure Boot for the kernel | The initial ramdisk isn't signed: it could be exchanged. The start is measured only for the sign-in with the finger (its secret is sealed in the TPM), and nothing else refuses to open after a change |
| A second, ordinary account | File rights, no access to the system's service without being at the computer and having the rights | |

## Not defended against

Hostile firmware or hardware, holes in the kernel that are not published, a state with time and means, and an administrator who is deceived
into typing the password. No system is completely safe, and this one doesn't claim to be.
