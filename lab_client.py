"""Read one assigned synthetic order from the local MedGuard exercise."""
import argparse
import json
import os
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def lookup(order_ref, key, port):
    request = Request(
        f"http://127.0.0.1:{port}/api/v1/lab/order-lookup",
        data=json.dumps({"order_ref": order_ref}).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
    )
    try:
        with urlopen(request, timeout=5) as response:
            return response.status, json.load(response)
    except HTTPError as error:
        return error.code, json.load(error)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("order_ref", nargs="+", help="Assigned synthetic order references")
    parser.add_argument("--port", type=int, default=5000)
    args = parser.parse_args()
    key = os.environ.get("MEDGUARD_VENDOR_KEY")
    if not key:
        parser.error("Set MEDGUARD_VENDOR_KEY.")
    for ref in args.order_ref:
        status, payload = lookup(ref, key, args.port)
        print(json.dumps({"status": status, **payload}, indent=2))


if __name__ == "__main__":
    main()
