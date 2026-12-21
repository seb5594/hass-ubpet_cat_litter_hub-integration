# Legacy FurryTail account setup

This guide records one working custom profile for the older FurryTail app that uses the AIRROBO cloud. It is a community observation, not a vendor-supported profile. Only one U.S. account was validated; other regions, app versions, and devices may use different values.

## Home Assistant fields

After the custom app fields from [PR #18](https://github.com/seb5594/hass-ubpet_cat_litter_hub-integration/pull/18) are available, use these values for the tested account:

| Field | Value |
| --- | --- |
| Provider / app | AIR PET / AIRROBO |
| Account server region | North America / global (NA) |
| Account country | United States (US) |
| Server URL | `https://apis.airrobo-home.com` |
| Product | `97001`, selected by the AIR PET provider profile |
| Custom app area code | Leave blank for the tested account |

Enter the email address or phone number and password used by the same legacy FurryTail app account. The custom App ID and app signing key belong to the app profile, not to the litter box label or Wi-Fi credentials. Enter locally supplied values in the custom fields; this repository does not publish the FurryTail App ID or signing key.

## Finding the app profile

The APK analyzed for this report was the legacy FurryTail Android app, package `com.jdm.jdmpet.overseas`, version 1.0.2 (424). The analyzed build used an `areaMap` bootstrap endpoint at `https://jdm-oversea.airrobo-home.com/catbox-server/app/areaMap` to obtain regional app configuration. This endpoint was observed in that APK; it is undocumented, may change, and is not a vendor-supported interface. Its current availability and behavior are not guaranteed.

Prefer values confirmed by the app vendor. If you use a copy of the app you are authorized to inspect, keep any extracted app configuration local. Do not put App IDs or signing keys in issues, logs, diagnostics, screenshots, or this repository. Do not upload the APK or a private traffic capture to obtain help. If you cannot get the profile values from a source you are authorized to use, ask the vendor rather than assuming values from another region or app.

## What has and has not been tested

- The U.S. legacy account authenticated and returned the already registered litter box using the AIRROBO HTTPS backend.
- An empty custom app area code worked for that account. This is why the form allows a blank value for custom profiles.
- The product value is selected through the AIR PET provider profile; it does not need to be copied into a separate field.
- Other FurryTail account regions, app builds, product mappings, and devices have not been validated.
- No MQTT, actuator, cleaning, or firmware-update commands are needed for this setup guide.

## Provenance and licensing scope

This guide does not grant permission to use or redistribute manufacturer app data. The project’s [app key note](APP_SCHLUESSEL.md) records that manufacturer permission for the existing bundled app keys has not been verified. That question also applies before considering a built-in FurryTail profile. A locally supplied key does not by itself resolve app terms or licensing questions.
