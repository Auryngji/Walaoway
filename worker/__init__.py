"""The Walaoway worker: one Python process between data.gov.my and the phones.

It is the only thing that talks to the upstream API. Browsers read the files it
writes, so the four-requests-a-minute limit is spent once, here, however many
people have the app open.

Standard library only. `python -m worker` runs it; see worker/__main__.py.
"""

__version__ = '0.3.0'
