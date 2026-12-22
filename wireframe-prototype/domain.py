"""Serve the prototype on a custom domain: ACM certificate (us-east-1) + CloudFront in front of the Lambda URL.

  python3 domain.py setup    request the certificate, create the CloudFront distribution, print the DNS records
  python3 domain.py attach   wait for the certificate to be issued, then add the domain to the distribution
  python3 domain.py status   show certificate and distribution state

DNS for sarbananda.tech is on Namecheap, so the two CNAME records printed by `setup` are added there by hand.
"""
import json
import subprocess
import sys
import time

DOMAIN = "sentinel.sarbananda.tech"
FUNCTION = "sentinel-vision-proto"
REGION = "ap-south-1"
COMMENT = "Sentinel Vision prototype"
CACHING_DISABLED = "4135ea2d-6df8-44a3-9df3-4b5a84be39ad"            # managed cache policy
ALL_VIEWER_EXCEPT_HOST = "b689b0a8-53d0-40ab-baf2-68738e2966ac"     # managed origin request policy


def aws(*args, region=None):
    cmd = ["aws", *args, "--output", "json"] + (["--region", region] if region else [])
    out = subprocess.run(cmd, capture_output=True, text=True)
    if out.returncode:
        raise SystemExit(f"aws {' '.join(args[:2])} failed: {out.stderr.strip()}")
    return json.loads(out.stdout) if out.stdout.strip() else {}


def find_cert():
    certs = aws("acm", "list-certificates", "--certificate-statuses", "PENDING_VALIDATION", "ISSUED",
                region="us-east-1")["CertificateSummaryList"]
    return next((c["CertificateArn"] for c in certs if c["DomainName"] == DOMAIN), None)


def find_distribution():
    items = aws("cloudfront", "list-distributions").get("DistributionList", {}).get("Items", [])
    return next((d for d in items if d.get("Comment") == COMMENT), None)


def cert_record(arn):
    for _ in range(20):
        opts = aws("acm", "describe-certificate", "--certificate-arn", arn, region="us-east-1")["Certificate"]
        rr = opts["DomainValidationOptions"][0].get("ResourceRecord")
        if rr:
            return opts["Status"], rr
        time.sleep(3)
    raise SystemExit("ACM did not return a validation record")


def namecheap_host(name):
    return name.rstrip(".").removesuffix(".sarbananda.tech")


def setup():
    arn = find_cert() or aws("acm", "request-certificate", "--domain-name", DOMAIN, "--validation-method", "DNS",
                             "--tags", "Key=project,Value=sentinel-vision-prototype",
                             region="us-east-1")["CertificateArn"]
    status, rr = cert_record(arn)
    dist = find_distribution()
    if not dist:
        origin = aws("lambda", "get-function-url-config", "--function-name", FUNCTION,
                     region=REGION)["FunctionUrl"].split("//")[1].rstrip("/")
        config = {
            "CallerReference": f"sentinel-vision-proto-{int(time.time())}", "Comment": COMMENT, "Enabled": True,
            "Origins": {"Quantity": 1, "Items": [{
                "Id": "lambda-url", "DomainName": origin,
                "CustomOriginConfig": {"HTTPPort": 80, "HTTPSPort": 443, "OriginProtocolPolicy": "https-only",
                                       "OriginSslProtocols": {"Quantity": 1, "Items": ["TLSv1.2"]},
                                       "OriginReadTimeout": 30, "OriginKeepaliveTimeout": 5}}]},
            "DefaultCacheBehavior": {
                "TargetOriginId": "lambda-url", "ViewerProtocolPolicy": "redirect-to-https", "Compress": True,
                "AllowedMethods": {"Quantity": 7, "Items": ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"],
                                   "CachedMethods": {"Quantity": 2, "Items": ["GET", "HEAD"]}},
                "CachePolicyId": CACHING_DISABLED, "OriginRequestPolicyId": ALL_VIEWER_EXCEPT_HOST},
            "PriceClass": "PriceClass_200", "HttpVersion": "http2and3",
        }
        dist = aws("cloudfront", "create-distribution", "--distribution-config", json.dumps(config))["Distribution"]
    print(json.dumps({"certificate": arn, "certificate_status": status, "distribution_id": dist["Id"],
                      "cloudfront_domain": dist["DomainName"],
                      "dns_records_for_namecheap": [
                          {"type": "CNAME", "host": namecheap_host(rr["Name"]), "value": rr["Value"].rstrip("."),
                           "purpose": "proves you own the domain so AWS can issue the certificate"},
                          {"type": "CNAME", "host": namecheap_host(DOMAIN + "."), "value": dist["DomainName"],
                           "purpose": "points sentinel.sarbananda.tech at the app"}]}, indent=2))


def attach(wait_minutes=180):
    arn, dist = find_cert(), find_distribution()
    if not arn or not dist:
        raise SystemExit("Run setup first.")
    deadline = time.time() + wait_minutes * 60
    while True:
        status = aws("acm", "describe-certificate", "--certificate-arn", arn, region="us-east-1")["Certificate"]["Status"]
        if status == "ISSUED":
            break
        if status != "PENDING_VALIDATION" or time.time() > deadline:
            raise SystemExit(f"Certificate status is {status}; the validation CNAME may be missing or wrong.")
        print(f"{time.strftime('%H:%M:%S')} certificate {status}, waiting for the DNS record…", flush=True)
        time.sleep(60)
    got = aws("cloudfront", "get-distribution-config", "--id", dist["Id"])
    config, etag = got["DistributionConfig"], got["ETag"]
    if DOMAIN not in config.get("Aliases", {}).get("Items", []):
        config["Aliases"] = {"Quantity": 1, "Items": [DOMAIN]}
        config["ViewerCertificate"] = {"ACMCertificateArn": arn, "SSLSupportMethod": "sni-only",
                                       "MinimumProtocolVersion": "TLSv1.2_2021"}
        aws("cloudfront", "update-distribution", "--id", dist["Id"], "--if-match", etag,
            "--distribution-config", json.dumps(config))
    print(f"Certificate issued and {DOMAIN} attached to distribution {dist['Id']} ({dist['DomainName']}).", flush=True)
    subprocess.run(["aws", "cloudfront", "wait", "distribution-deployed", "--id", dist["Id"]])
    print("Distribution deployed.", flush=True)


def status():
    arn, dist = find_cert(), find_distribution()
    cert = aws("acm", "describe-certificate", "--certificate-arn", arn, region="us-east-1")["Certificate"] if arn else {}
    print(json.dumps({"certificate_status": cert.get("Status"), "distribution": dist and {
        "id": dist["Id"], "domain": dist["DomainName"], "status": dist["Status"],
        "aliases": dist.get("Aliases", {}).get("Items", [])}}, indent=2))


if __name__ == "__main__":
    {"setup": setup, "attach": attach, "status": status}[sys.argv[1] if len(sys.argv) > 1 else "status"]()
