"""All decoders, in the order they appear on screen. Add new ones here."""
from .audio import AudioDecoder
from .sensors import SensorDecoder
from .adsb import AdsbDecoder
from .aprs import AprsDecoder
from .sstv import SstvDecoder

REGISTRY = [AudioDecoder(), SensorDecoder(), AdsbDecoder(), AprsDecoder(), SstvDecoder()]
