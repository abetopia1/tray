# Google sign-in client

Google is Qotion's only sign-in. You need a free client of your own, and only you can create it.
It takes about 10 minutes.

`install.sh` prints a redirect address like this one. Keep it at hand:

```text
https://<your-mac>.<your-tailnet>.ts.net/api/auth/callback/google
```

It has `:8443` after `ts.net` if something else on the Mac already uses the default port.

## 1. Project

1. Open [console.cloud.google.com](https://console.cloud.google.com/) with the Google account you will use for Qotion.
2. Open the project menu at the top and choose **New project**. Name it `Qotion`.
3. Select the new project in the same menu.

## 2. Consent screen

1. Open [Google Auth Platform](https://console.cloud.google.com/auth/overview) and click **Get started**.
2. App name: `Qotion`. User support email: your own.
3. Audience: **External**.
4. Contact information: your own email. Accept the policy and create it.
5. Leave the publishing status on **Testing**.

## 3. Test user

1. Open [Audience](https://console.cloud.google.com/auth/audience).
2. Under **Test users**, add the Google account you will sign in with.

Google refuses every account that is not on this list. This is a second lock on top of Qotion's own.

## 4. Client

1. Open [Clients](https://console.cloud.google.com/auth/clients) and click **Create client**.
2. Application type: **Web application**. Name: `Qotion`.
3. Leave the JavaScript origins empty.
4. Under **Authorised redirect URIs**, add the address `install.sh` printed. It must match exactly.
5. Click **Create**, then **Download JSON** in the window that opens.

Google shows the secret only once. If you closed the window, open the client, click **Add secret** and
download the JSON for the new secret.

## 5. Finish

1. Leave the file in Downloads and keep its name, `client_secret_….json`.
2. Go back to Terminal and press Return, or run `install.sh` again.
3. Delete the file from Downloads once you are signed in. Qotion has its own copy in `~/qotion/.env`.

## Problems

| Message | Fix |
|---|---|
| `redirect_uri_mismatch` | The address on the client differs from the printed one. Copy it again. |
| `access_denied` | Your account is not under Test users. |
| "No client file in Downloads lists that address yet" | Add the address to the client, then download the JSON again. |
| "not a 'Web application' client" | The type was Desktop or something else. Create a new client. |

What Google learns is that you signed in to an app you named Qotion, and when. It never receives your pages.

These labels come from Qotion's own guide and Google's help as of December 2026. Google renames them now and then.
