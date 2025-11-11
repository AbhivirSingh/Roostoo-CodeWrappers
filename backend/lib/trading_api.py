
# -*- coding: utf-8 -*-

import requests
import hashlib
import hmac
import time

# Import config.py from the backend directory
import sys
import os
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
import config


API_KEY = config.ROOSTOO_API_KEY
SECRET = config.ROOSTOO_API_SECRET

BASE_URL = "https://mock-api.roostoo.com"


def generate_signature(params):
    query_string = '&'.join(["{}={}".format(k, params[k])
                             for k in sorted(params.keys())])
    us = SECRET.encode('utf-8')
    m = hmac.new(us, query_string.encode('utf-8'), hashlib.sha256)
    return m.hexdigest()


def get_server_time():
    r = requests.get(
        BASE_URL + "/v3/serverTime",
    )
    # print r.status_code, r.text
    return r.json()


def get_ex_info():
    r = requests.get(
        BASE_URL + "/v3/exchangeInfo",
    )
    # print r.status_code, r.text
    return r.json()


def get_ticker(pair=None):
    payload = {
        "timestamp": int(time.time()),
    }
    if pair:
        payload["pair"] = pair

    r = requests.get(
        BASE_URL + "/v3/ticker",
        params=payload,
    )
    # print r.status_code, r.text
    return r.json()


def get_balance():
    payload = {
        "timestamp": int(time.time()) * 1000,
    }

    r = requests.get(
        BASE_URL + "/v3/balance",
        params=payload,
        headers={"RST-API-KEY": API_KEY,
                 "MSG-SIGNATURE": generate_signature(payload)}
    )
    # print r.status_code, r.text
    return r.json()


def place_order(coin, side, qty, price=None):
    payload = {
        "timestamp": int(time.time()) * 1000,
        "pair": coin + "/USD",
        "side": side,
        "quantity": qty,
    }

    if not price:
        payload['type'] = "MARKET"
    else:
        payload['type'] = "LIMIT"
        payload['price'] = price

    r = requests.post(
        BASE_URL + "/v3/place_order",
        data=payload,
        headers={"RST-API-KEY": API_KEY,
                 "MSG-SIGNATURE": generate_signature(payload)}
    )
    return r.json()
    # print r.status_code, r.text


def cancel_order(order_id=None,pair=None):
    payload = {
        "timestamp": int(time.time()) * 1000,
        # "order_id": order_id,
    }
    if order_id:
        payload["order_id"]=order_id
    elif pair:
        payload["pair"]=pair
    r = requests.post(
        BASE_URL + "/v3/cancel_order",
        data=payload,
        headers={"RST-API-KEY": API_KEY,
                 "MSG-SIGNATURE": generate_signature(payload)}
    )
    return r.json()
    # print r.status_code, r.text


def query_order(order_id=None, pair=None, pending_only=False):
    payload = {
        "timestamp": int(time.time())*1000,
        # "order_id": 77,
        # "pair": "SUI/USD",
        # "pending_only": True,
    }
    if order_id:
        payload["order_id"]=order_id
    elif pair:
        payload["pair"]=pair
    elif pending_only:
        payload["pending_only"]=pending_only

    r = requests.post(
        BASE_URL + "/v3/query_order",
        data=payload,
        headers={"RST-API-KEY": API_KEY,
                 "MSG-SIGNATURE": generate_signature(payload)}
    )
    return r.json()
    # print r.status_code, r.text


def pending_count():
    payload = {
        "timestamp": int(time.time()) * 1000,
    }

    r = requests.get(
        BASE_URL + "/v3/pending_count",
        params=payload,
        headers={"RST-API-KEY": API_KEY,
                 "MSG-SIGNATURE": generate_signature(payload)}
    )
    # print r.status_code, r.text
    return r.json()

