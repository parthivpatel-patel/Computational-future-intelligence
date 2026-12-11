"""Local-only single-user reporting server for development and private evaluation.

Not a production web server. Do not proxy or tunnel this listener to other
machines. Credentials are supplied via the trusted process environment.
"""
import argparse
import os
from pathlib import Path
import sys
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

from .report_api import Credential, ReportApplication, token_digest
from .storage import SQLiteStore, StorageError
import sqlite3


class LocalServer(WSGIServer):
    def get_request(self):
        sock,address=super().get_request()
        sock.settimeout(5)
        return sock,address

    def handle_error(self,request,client_address):
        # Do not print request data or internal exception details.
        print("Local report request failed.",file=sys.stderr)


class LocalHandler(WSGIRequestHandler):
    def log_message(self,format,*args):
        # The default handler logs request targets, which may contain secrets.
        pass

    def address_string(self):
        return self.client_address[0]


def credentials_from_env(environ):
    credentials=[]
    for variable,scope in (("CFI_REPORT_TOKEN","report:read"),
                           ("CFI_SCREEN_TOKEN","screen:read"),
                           ("CFI_RESEARCH_TOKEN","research:read")):
        if variable in environ:
            credentials.append(Credential(token_digest(environ[variable]),frozenset([scope])))
    if not credentials:
        raise ValueError("at least one credential required")
    return tuple(credentials)


def create_server(database, *, credentials, port=8765):
    if type(port) is not int or not 0<=port<=65535:
        raise ValueError("invalid port")
    path=Path(database).resolve(strict=True)
    if not path.is_file():
        raise ValueError("existing database required")
    # Verify/migrate before binding. The host directory and database are trusted.
    with SQLiteStore(path) as store:
        store.check_integrity()
    app=ReportApplication(lambda:SQLiteStore(path),credentials)

    def local_only(environ,start_response):
        # Reject unexpected Host headers even if a browser resolves an external
        # hostname to loopback. Bearer tokens are still required by the app.
        host=environ.get("HTTP_HOST","")
        if host not in (f"127.0.0.1:{server.server_port}", "127.0.0.1"):
            body=b'{"error":"invalid_host"}'
            start_response("400 Bad Request",[("Content-Type","application/json"),
                ("Content-Length",str(len(body))),("Cache-Control","no-store")])
            return [body]
        return app(environ,start_response)

    server=make_server("127.0.0.1",port,local_only,
                       server_class=LocalServer,handler_class=LocalHandler)
    return server


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database",required=True)
    parser.add_argument("--port",type=int,default=8765)
    args=parser.parse_args(argv)
    try:
        credentials=credentials_from_env(os.environ)
        with create_server(args.database,credentials=credentials,port=args.port) as server:
            print(f"Local reporting server: http://127.0.0.1:{server.server_port}",flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        return 0
    except (ValueError,OSError,StorageError,sqlite3.Error):
        print("Local server startup failed; check configuration and database.",file=sys.stderr)
        return 2
    return 0


if __name__=="__main__":
    sys.exit(main())
