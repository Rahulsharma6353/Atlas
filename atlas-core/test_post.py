import urllib.request
import urllib.error


def main():
    req = urllib.request.Request("http://127.0.0.1:9120/api/google/status", method="POST", data=b"{}")
    try:
        with urllib.request.urlopen(req) as resp:
            print(f"Status: {resp.status}")
            print(f"Body: {resp.read().decode('utf-8')}")
    except urllib.error.HTTPError as e:
        print(f"Status: {e.code}")
        print(f"Body: {e.read().decode('utf-8')}")
    except Exception as e:
        print(f"Error: {e}")


if __name__ == "__main__":
    main()
