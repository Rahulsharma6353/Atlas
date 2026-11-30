# Google Connected Apps Setup

Follow these 6 steps to configure Atlas with a Google OAuth client:

1. **Create a Google Cloud Project**: Go to the [Google Cloud Console](https://console.cloud.google.com/) and create a new project (e.g., "Atlas Home").
2. **Enable APIs**: Navigate to **APIs & Services > Library** and enable the following APIs:
   - Gmail API
   - Google Calendar API
   - Google Drive API
3. **Configure OAuth Consent Screen**:
   - Go to **APIs & Services > OAuth consent screen**.
   - Choose **External** (or **Internal** if using a Workspace account) and click Create.
   - Fill in the required app details (App name, Support email, Developer contact).
   - Add the following scopes:
     - `.../auth/gmail.readonly`
     - `.../auth/calendar.readonly`
     - `.../auth/drive.readonly`
   - Add your Google account email as a **Test User**.
4. **Create OAuth Client ID**:
   - Go to **APIs & Services > Credentials**.
   - Click **Create Credentials > OAuth client ID**.
   - Choose **Desktop app** (or **Web application** with a loopback URI of `http://127.0.0.1:9120/api/google/callback`). For Atlas's loopback, Desktop app is recommended.
   - Name it (e.g., "Atlas Local Server") and click Create.
5. **Download Client Secret**:
   - Click **Download JSON** for the created OAuth Client. This file contains your `client_id` and `client_secret`.
6. **Configure Atlas**:
   - Open the Atlas Dashboard and go to **Settings > AI**.
   - In the "Google OAuth client" row, paste the entire JSON content from the downloaded file into the input box and click **Save**.
   - Finally, navigate to **Apps**, and you will now be able to click **Connect** on Gmail, Calendar, and Drive rows to complete the OAuth loopback flow.
