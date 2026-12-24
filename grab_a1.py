#!/usr/bin/env python3
"""Retry launching one Oracle Cloud Always Free Ampere A1 instance.

Safety defaults:
- Without --launch this only performs read-only preflight checks.
- Refuses to exceed the Always Free A1 total of 2 OCPUs / 12 GB.
- Refuses to run when an instance with the same display name already exists.
- Only retries capacity errors and HTTP 429; every other error stops the run.
- Does not specify a fault domain (Oracle recommends omitting it when a
  fault domain is out of capacity).

Prerequisites: `pip install oci`, an OCI API signing key configured in
~/.oci/config, an existing VCN with a public subnet in the home region,
and an SSH public key file. Never paste the API private key, account
password, or card details into chat.
"""

import argparse
import random
import sys
import time
from datetime import datetime, timedelta

SHAPE = "VM.Standard.A1.Flex"
MAX_OCPUS = 2.0
MAX_MEMORY_GB = 12.0
ACTIVE_STATES = {"PROVISIONING", "STARTING", "RUNNING", "STOPPING", "STOPPED"}


def log(message):
    print(f"[{datetime.now().astimezone().isoformat(timespec='seconds')}] {message}", flush=True)


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", default="DEFAULT", help="OCI config profile (default: DEFAULT)")
    parser.add_argument(
        "--expect-region",
        choices=["ap-osaka-1", "us-phoenix-1"],
        help="Refuse to run unless the OCI config region matches this home region",
    )
    parser.add_argument("--display-name", default="free-a1", help="Instance display name")
    parser.add_argument("--ssh-public-key-file", help="Path to SSH public key (required with --launch)")
    parser.add_argument("--subnet-id", help="Public subnet OCID; auto-discovered when omitted")
    parser.add_argument("--image-id", help="Ubuntu ARM image OCID; latest matching image auto-discovered when omitted")
    parser.add_argument("--boot-volume-gb", type=int, default=50, help="Boot volume size in GB (default: 50)")
    parser.add_argument(
        "--allow-smaller",
        action="store_true",
        help="If 2 OCPU/12 GB has no capacity, also try 1 OCPU/6 GB in the same pass",
    )
    parser.add_argument("--interval-seconds", type=int, default=120,
                        help="Wait between full availability-domain passes (default: 120)")
    parser.add_argument("--max-minutes", type=int, default=240,
                        help="Stop retrying after this many minutes (default: 240)")
    parser.add_argument("--launch", action="store_true",
                        help="Actually attempt to create the instance; omitted = read-only check only")
    return parser.parse_args()


def is_capacity_error(error):
    text = f"{getattr(error, 'code', '')} {getattr(error, 'message', '')}".lower()
    return "out of host capacity" in text or "out of capacity" in text


def existing_a1_usage(compute, compartment_id, display_name):
    """Return (ocpus, memory_gb, same_name_instance_or_None)."""
    ocpus = memory = 0.0
    same_name = None
    response = compute.list_instances(compartment_id=compartment_id)
    for instance in response.data:
        if instance.lifecycle_state not in ACTIVE_STATES:
            continue
        if instance.display_name == display_name:
            same_name = instance
        if instance.shape == SHAPE and instance.shape_config:
            ocpus += float(instance.shape_config.ocpus or 0)
            memory += float(instance.shape_config.memory_in_gbs or 0)
    return ocpus, memory, same_name


def find_public_subnet(network, compartment_id):
    for vcn in network.list_vcns(compartment_id=compartment_id).data:
        if vcn.lifecycle_state != "AVAILABLE":
            continue
        for subnet in network.list_subnets(compartment_id=compartment_id, vcn_id=vcn.id).data:
            if subnet.lifecycle_state == "AVAILABLE" and not subnet.prohibit_public_ip_on_vnic:
                return subnet
    return None


def find_ubuntu_arm_image(compute, compartment_id):
    images = compute.list_images(
        compartment_id=compartment_id,
        operating_system="Canonical Ubuntu",
        shape=SHAPE,
        sort_by="TIMECREATED",
        sort_order="DESC",
    ).data
    for image in images:
        name = (image.display_name or "").lower()
        if "aarch64" in name and image.lifecycle_state == "AVAILABLE":
            return image
    return images[0] if images else None


def main():
    args = parse_args()
    if args.interval_seconds < 30:
        sys.exit("--interval-seconds must be at least 30 to avoid rate limiting.")
    if args.boot_volume_gb < 50:
        sys.exit("--boot-volume-gb must be at least 50.")
    if args.launch and not args.ssh_public_key_file:
        sys.exit("--ssh-public-key-file is required with --launch.")

    try:
        import oci
    except ImportError:
        sys.exit("Missing dependency: run `pip install oci` first.")

    config = oci.config.from_file(profile_name=args.profile)
    oci.config.validate_config(config)
    region = config.get("region")
    tenancy = config["tenancy"]
    log(f"Config region: {region}")
    if args.expect_region and region != args.expect_region:
        sys.exit(
            f"Region mismatch: config is {region}, expected home region {args.expect_region}. "
            "Always Free instances must be created in the home region; stopping."
        )

    compute = oci.core.ComputeClient(config)
    network = oci.core.VirtualNetworkClient(config)
    identity = oci.identity.IdentityClient(config)

    ads = identity.list_availability_domains(compartment_id=tenancy).data
    log(f"Availability domains ({len(ads)}): {', '.join(ad.name for ad in ads)}")

    used_ocpus, used_memory, same_name = existing_a1_usage(compute, tenancy, args.display_name)
    log(f"Existing active A1 usage: {used_ocpus:g} OCPU / {used_memory:g} GB "
        f"(Always Free ceiling: {MAX_OCPUS:g} OCPU / {MAX_MEMORY_GB:g} GB)")
    if same_name is not None:
        log(f"Instance '{args.display_name}' already exists "
            f"({same_name.lifecycle_state}, {same_name.id}). Nothing to do.")
        return 0

    subnet_id = args.subnet_id
    if not subnet_id:
        subnet = find_public_subnet(network, tenancy)
        if subnet is None:
            sys.exit("No public subnet found. Create a VCN with the Console wizard "
                     "(VCN with Internet Connectivity) in the home region, then rerun.")
        subnet_id = subnet.id
        log(f"Public subnet: {subnet.display_name} ({subnet_id})")

    image_id = args.image_id
    if not image_id:
        image = find_ubuntu_arm_image(compute, tenancy)
        if image is None:
            sys.exit("No Canonical Ubuntu ARM image found for this shape/region.")
        image_id = image.id
        log(f"Image: {image.display_name} ({image_id})")

    sizes = [(2.0, 12.0)]
    if args.allow_smaller:
        sizes.append((1.0, 6.0))
    sizes = [(o, m) for o, m in sizes
             if used_ocpus + o <= MAX_OCPUS and used_memory + m <= MAX_MEMORY_GB]
    if not sizes:
        sys.exit("Existing A1 usage leaves no room within 2 OCPU / 12 GB; refusing to launch.")

    if not args.launch:
        log("Read-only check passed. Rerun with --launch and --ssh-public-key-file to start retrying.")
        return 0

    with open(args.ssh_public_key_file, "r", encoding="utf-8") as handle:
        ssh_key = handle.read().strip()
    if not ssh_key.startswith(("ssh-", "ecdsa-", "sk-")):
        sys.exit("SSH public key file does not look like a public key; stopping.")

    deadline = datetime.now() + timedelta(minutes=args.max_minutes)
    wait = args.interval_seconds
    attempt_pass = 0
    while datetime.now() < deadline:
        attempt_pass += 1
        # Re-check before every pass so a manual/earlier success cannot duplicate.
        _, _, same_name = existing_a1_usage(compute, tenancy, args.display_name)
        if same_name is not None:
            log(f"Instance '{args.display_name}' now exists ({same_name.lifecycle_state}). Stopping.")
            return 0

        rate_limited = False
        for ocpus, memory in sizes:
            for ad in ads:
                details = oci.core.models.LaunchInstanceDetails(
                    compartment_id=tenancy,
                    display_name=args.display_name,
                    availability_domain=ad.name,
                    shape=SHAPE,
                    shape_config=oci.core.models.LaunchInstanceShapeConfigDetails(
                        ocpus=ocpus, memory_in_gbs=memory
                    ),
                    source_details=oci.core.models.InstanceSourceViaImageDetails(
                        image_id=image_id, boot_volume_size_in_gbs=args.boot_volume_gb
                    ),
                    create_vnic_details=oci.core.models.CreateVnicDetails(
                        subnet_id=subnet_id, assign_public_ip=True
                    ),
                    metadata={"ssh_authorized_keys": ssh_key},
                )
                try:
                    instance = compute.launch_instance(details).data
                except oci.exceptions.ServiceError as error:
                    if is_capacity_error(error):
                        log(f"Pass {attempt_pass}: no capacity for {ocpus:g} OCPU/{memory:g} GB in {ad.name}.")
                        continue
                    if error.status == 429:
                        log(f"Pass {attempt_pass}: rate limited (429) in {ad.name}; backing off.")
                        rate_limited = True
                        break
                    raise
                log(f"SUCCESS: created {instance.display_name} ({ocpus:g} OCPU/{memory:g} GB) "
                    f"in {ad.name}, state={instance.lifecycle_state}, id={instance.id}")
                log("Wait for RUNNING in the Console, then SSH as user 'ubuntu' with your private key.")
                return 0
            if rate_limited:
                break

        remaining = (deadline - datetime.now()).total_seconds()
        if remaining <= 0:
            break
        sleep_for = min(wait * (3 if rate_limited else 1) + random.uniform(0, 15), remaining)
        log(f"Pass {attempt_pass} finished without capacity; waiting {sleep_for:.0f}s.")
        time.sleep(sleep_for)
        wait = min(wait * 1.5, 900)  # gentle backoff, capped at 15 minutes

    log(f"Stopped after {args.max_minutes} minutes without capacity. "
        "This is common for Always Free A1; rerun later rather than shortening the interval.")
    return 2


if __name__ == "__main__":
    sys.exit(main())
