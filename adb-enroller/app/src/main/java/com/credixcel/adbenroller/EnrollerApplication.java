package com.credixcel.adbenroller;

import android.app.Application;

/**
 * The ADB client uses the bundled Conscrypt provider. No hidden-API
 * exemptions are required or enabled by this application.
 */
public class EnrollerApplication extends Application {
    @Override public void onCreate() {
        super.onCreate();
    }
}
