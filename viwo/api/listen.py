"""The HTTP server's listening socket (doc 12.5): quiet about clients that went away, and
alone on its port."""

import os
import socket
import sys
from http.server import ThreadingHTTPServer

from .ranges import ABORTED


class QuietServer(ThreadingHTTPServer):
    """socketserver prints every handler exception; a client that went away is not one. The
    port is this server's alone: on Windows SO_REUSEADDR (http.server's default) lets a second
    process listen on a port already in use, so there the socket is bound exclusively."""

    allow_reuse_address = os.name != "nt"

    def server_bind(self) -> None:
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def handle_error(self, request, client_address) -> None:
        if not isinstance(sys.exc_info()[1], ABORTED):
            super().handle_error(request, client_address)
