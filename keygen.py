import hashlib
import sys


LICENSE_SECRET = "ITALO-DIGITAL-SECRET"


def generate_license_key(hardware_id: str) -> str:
    """Generate a 16-character license key formatted as XXXX-XXXX-XXXX-XXXX from Hardware ID."""
    clean_hw = hardware_id.strip().upper()
    raw_hash = hashlib.sha256(f"{clean_hw}-{LICENSE_SECRET}".encode("utf-8")).hexdigest()[:16].upper()
    return f"{raw_hash[:4]}-{raw_hash[4:8]}-{raw_hash[8:12]}-{raw_hash[12:16]}"


def main():
    print("=" * 60)
    print(" SuperPOS License Key Generator | ITALO-DIGITAL Admin")
    print("=" * 60)

    if len(sys.argv) > 1:
        hw_id = sys.argv[1].strip()
    else:
        try:
            hw_id = input("\nEnter Client Hardware ID (e.g. XXXX-XXXX-XXXX): ").strip()
        except (KeyboardInterrupt, EOFError):
            print("\nAborted.")
            return

    if not hw_id:
        print("\n[ERROR] Hardware ID cannot be empty.")
        return

    key = generate_license_key(hw_id)
    print("\n------------------------------------------------------------")
    print(f"Hardware ID: {hw_id.upper()}")
    print(f"License Key: {key}")
    print("------------------------------------------------------------\n")


if __name__ == "__main__":
    main()
