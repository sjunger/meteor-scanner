"""Kleine Weboberflaeche fuers Heimnetz.

Ein eigener Prozess neben dem Scanner, der nur liest: Datenbank, Ereignis-
ordner, Archiv-Zeitstempel und Protokoll.  So laesst er sich jederzeit
starten und beenden, ohne den Empfang anzufassen - auch mitten in einem
Strom wie den Geminiden.
"""
from .server import Station, ReportJob, lan_client, make_server, serve

__all__ = ["Station", "ReportJob", "lan_client", "make_server", "serve"]
