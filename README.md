# thermoprinter_pima

A few Python scripts for the little Alere Pima thermal printer made by GeBE.
They run on Linux and print over USB or through a FRITZ!Box. No CUPS needed.

## Getting started

Use four rechargeable NiMH cells. The printer charges them over USB,
so leave disposable batteries out.

```sh
sudo apt install python3.12-venv fonts-dejavu-core fonts-noto-cjk
./install.sh
./pima.py --test
```

The scripts pick up the local `.venv` automatically.
If the printer is plugged into your FRITZ!Box, run
`export PIMA_DEVICE=fritz.box` first or add `-d fritz.box` to a command.

```sh
./pima.py -t "Hello world"
./pima.py -i photo.jpg
./kanji.py
./woche.py
```

`kanji.py` prints five kanji and example sentences. Fold the bottom of the
slip over to hide the readings and translations. `woche.py` prints Algol
minima and visible ISS passes for the next seven days.

Add `--preview sample.png` to save paper. Run any script with `--help`
for more options.

## Settings

To change the default location (Berlin), set a printer or use Misfin,
copy the example and edit your local copy.

```sh
mkdir -p ~/.config/pima-tools
cp -n config.example.toml ~/.config/pima-tools/config.toml
```

## Misfin

For [cipres/misfin](https://gitlab.com/cipres/misfin) 1.3.7 with Maildir.
Set the host and PEM file path in your config. Keep your private key
outside the repository.

```sh
./misfin.py --fetch
./misfin.py --list
./misfin.py --print 5
```

Check the server fingerprint on first use. To print only future mail,
run `./misfin.py --clear` once before starting the loop. Otherwise the
whole inbox may print. Clearing the queue leaves your mail intact.

`./misfin.py --loop` checks for mail hourly from 08:00 to 21:00 Berlin time.
