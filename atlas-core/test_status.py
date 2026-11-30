import urllib.request
import api_security


def main():
    token = api_security.get_token()
    req = urllib.request.Request("http://127.0.0.1:9120/api/google/status", headers={"X-Atlas-Token": token})
    try:
        with urllib.request.urlopen(req) as resp:
            print(f"Status: {resp.status}")
            print(f"Body: {resp.read().decode('utf-8')}")
    except Exception as e:
        print(f"Error: {e}")


if __name__ == "__main__":
    main()
