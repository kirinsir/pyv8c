"""RSA-OAEP: an SPKI public key encrypts, the matching PKCS8 private key decrypts."""

import json

import pytest
from Crypto.PublicKey import RSA


async def run_crypto(page, script):
    await page.set_content("<!doctype html>", url="https://repro.test/", wait_until="commit")
    page.evaluate(
        "globalThis.cryptoResult = null; (async () => {" + script + "})().then("
        "value => { cryptoResult = {value}; },"
        "error => { cryptoResult = {error: String(error)}; }); 'scheduled'"
    )
    await page.wait_for("cryptoResult !== null", timeout=3)
    result = json.loads(page.evaluate("JSON.stringify(cryptoResult)"))
    assert "error" not in result, result
    return result["value"]


def _pair():
    key = RSA.generate(2048)
    return key.publickey().export_key(format="DER"), key.export_key(format="DER", pkcs=8)


@pytest.mark.parametrize("hash_name", ["SHA-1", "SHA-256"])
async def test_rsa_oaep_round_trip(page, hash_name):
    public, private = _pair()
    vector = json.dumps({
        "public": public.hex(),
        "private": private.hex(),
        "hash": hash_name,
        "plaintext": "browserScan",
    })
    result = await run_crypto(page, """
        const vector = VECTOR;
        const fromHex = text => Uint8Array.from(text.match(/../g), x => parseInt(x, 16));
        const subtle = crypto.subtle;
        const params = {name: 'RSA-OAEP', hash: vector.hash};
        const publicKey = await subtle.importKey('spki', fromHex(vector.public),
                                                 params, true, ['encrypt']);
        const privateKey = await subtle.importKey('pkcs8', fromHex(vector.private),
                                                  {name: 'RSA-OAEP', hash: {name: vector.hash}},
                                                  false, ['decrypt']);
        const encoded = new TextEncoder().encode(vector.plaintext);
        const encrypted = new Uint8Array(await subtle.encrypt({name: 'RSA-OAEP'}, publicKey, encoded));
        const decrypted = await subtle.decrypt({name: 'RSA-OAEP'}, privateKey, encrypted);
        const text = new TextDecoder().decode(decrypted);
        const publicDecrypt = await subtle.decrypt({name: 'RSA-OAEP'}, publicKey, encrypted)
            .then(() => 'accepted', error => error.name);
        const privateEncrypt = await subtle.encrypt({name: 'RSA-OAEP'}, privateKey, encoded)
            .then(() => 'accepted', error => error.name);
        return {
            publicType: publicKey.type,
            privateType: privateKey.type,
            hash: publicKey.algorithm.hash.name,
            name: publicKey.algorithm.name,
            modulus: publicKey.algorithm.modulusLength,
            length: encrypted.byteLength,
            text,
            publicDecrypt,
            privateEncrypt,
        };
    """.replace("VECTOR", vector))
    assert result == {
        "publicType": "public",
        "privateType": "private",
        "hash": hash_name,
        "name": "RSA-OAEP",
        "modulus": 2048,
        "length": 256,
        "text": "browserScan",
        "publicDecrypt": "InvalidAccessError",
        "privateEncrypt": "InvalidAccessError",
    }


async def test_rsa_oaep_rejects_invalid_operations(page):
    public, private = _pair()
    vector = json.dumps({"public": public.hex(), "private": private.hex()})
    assert await run_crypto(page, """
        const vector = VECTOR;
        const fromHex = text => Uint8Array.from(text.match(/../g), x => parseInt(x, 16));
        const subtle = crypto.subtle;
        const params = {name: 'RSA-OAEP', hash: 'SHA-1'};
        const publicKey = await subtle.importKey('spki', fromHex(vector.public),
                                                 params, true, ['encrypt']);
        const privateKey = await subtle.importKey('pkcs8', fromHex(vector.private),
                                                  params, false, ['decrypt']);
        const encrypted = new Uint8Array(await subtle.encrypt(
            {name: 'RSA-OAEP'}, publicKey, new Uint8Array([1, 2, 3])));
        encrypted[encrypted.length - 1] ^= 1;
        const errors = {};
        for (const [label, call] of Object.entries({
            badSpki: () => subtle.importKey('spki', new Uint8Array([1, 2, 3]),
                                           params, false, ['encrypt']),
            rawFormat: () => subtle.importKey('raw', fromHex(vector.public),
                                             params, false, ['encrypt']),
            tooLong: () => subtle.encrypt({name: 'RSA-OAEP'}, publicKey, new Uint8Array(300)),
            badCiphertext: () => subtle.decrypt({name: 'RSA-OAEP'}, privateKey, encrypted),
            missingHash: () => subtle.importKey('spki', fromHex(vector.public),
                                               {name: 'RSA-OAEP'}, false, ['encrypt']),
        })) {
            errors[label] = await call().then(() => 'accepted', error => error.name);
        }
        let usage = 'accepted';
        try {
            await subtle.importKey('spki', fromHex(vector.public), params, false, ['decrypt']);
        } catch (error) {
            usage = error.name;
        }
        errors.publicDecryptUsage = usage;
        return errors;
    """.replace("VECTOR", vector)) == {
        "badSpki": "DataError",
        "rawFormat": "NotSupportedError",
        "tooLong": "OperationError",
        "badCiphertext": "OperationError",
        "missingHash": "TypeError",
        "publicDecryptUsage": "SyntaxError",
    }
