"""Gives CloudFront the secret that proves a request came through it: python tools/origin_key.py <key-value store ARN>

The key is made here the first time and kept in Parameter Store, where the functions read it. It is never printed
and never known to Terraform. Safe to run again: it changes nothing when both places already agree.

To change the key: set the parameter to "new,old", wait 5 minutes, deploy, then set it to "new".
Needs boto3 and awscrt, because this store only takes requests signed the SigV4A way.
"""
import os
import secrets
import sys
import time

NAME = os.environ.get("SSM_PREFIX", "/slabwood/prod") + "/origin-key"


def code(e: Exception) -> str:
    return getattr(e, "response", {}).get("Error", {}).get("Code", "") or type(e).__name__


def read(ssm) -> str | None:
    try:
        return ssm.get_parameter(Name=NAME, WithDecryption=True)["Parameter"]["Value"]
    except ssm.exceptions.ParameterNotFound:
        return None


def current(ssm) -> str:
    """The key CloudFront shall send: the first one in the parameter. Made if there is none."""
    value = read(ssm)
    if value is None:
        try:
            ssm.put_parameter(Name=NAME, Value=secrets.token_hex(32), Type="SecureString", Overwrite=False,
                              Tags=[{"Key": "app", "Value": "slabwood"}])
        except ssm.exceptions.ParameterAlreadyExists:
            pass                                     # someone else was first: use theirs
        for _ in range(10):                          # a new parameter can take a moment to show
            if (value := read(ssm)) is not None:
                break
            time.sleep(1)
    key = (value or "").split(",")[0].strip()
    if len(key) < 32:                                # an empty key would open the API to everyone
        sys.exit("The origin key in Parameter Store is missing or too short")
    return key


def publish(kvs, arn: str, key: str, tries: int = 6) -> bool:
    """True if the store was changed."""
    for left in range(tries - 1, -1, -1):
        try:
            tag = kvs.describe_key_value_store(KvsARN=arn)["ETag"]
            try:
                if kvs.get_key(KvsARN=arn, Key="origin")["Value"] == key:
                    return False
            except kvs.exceptions.ResourceNotFoundException:
                pass                                 # the first time
            kvs.put_key(KvsARN=arn, Key="origin", Value=key, IfMatch=tag)
            return True
        except Exception as e:                       # a store that was just made is not always ready
            if not left or code(e) not in ("ConflictException", "ResourceNotFoundException", "InternalServerException"):
                raise
            time.sleep(5)
    return False


def main() -> None:
    if len(sys.argv) != 2 or ":key-value-store/" not in sys.argv[1]:
        sys.exit(__doc__)
    import boto3
    try:
        key = current(boto3.client("ssm", region_name="eu-north-1"))
        changed = publish(boto3.client("cloudfront-keyvaluestore", region_name="us-east-1"), sys.argv[1], key)
    except Exception as e:                           # only the kind of error: a full one could repeat what was sent
        sys.exit(f"Origin key failed: {code(e)}")
    print("Origin key sent to CloudFront" if changed else "Origin key unchanged")


if __name__ == "__main__":
    main()
