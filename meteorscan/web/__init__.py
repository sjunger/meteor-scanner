"""Small web interface for the home network.

A process of its own next to the scanner that only reads: database, event
folders, archive time stamps and log.  It can thus be started and stopped at
any time without touching the reception - even in the middle of a shower
like the Geminids.
"""
from .server import Station, ReportJob, lan_client, make_server, serve

__all__ = ["Station", "ReportJob", "lan_client", "make_server", "serve"]
