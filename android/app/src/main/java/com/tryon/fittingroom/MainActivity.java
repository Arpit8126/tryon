package com.tryon.fittingroom;

import android.content.ContentValues;
import android.media.MediaScannerConnection;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.provider.MediaStore;
import android.util.Base64;
import com.getcapacitor.BridgeActivity;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import java.io.File;
import java.io.FileOutputStream;
import java.io.OutputStream;

public class MainActivity extends BridgeActivity {

    @Override
    public void onCreate(Bundle savedInstanceState) {
        registerPlugin(TryOnNativePlugin.class);
        super.onCreate(savedInstanceState);
    }

    @CapacitorPlugin(name = "TryOnNative")
    public static class TryOnNativePlugin extends Plugin {

        @PluginMethod
        public void saveImage(PluginCall call) {
            String base64 = call.getString("data");
            String filename = call.getString("filename", "try-on-look.png");
            if (base64 == null || base64.isEmpty()) {
                call.reject("Missing image data");
                return;
            }
            if (base64.contains(",")) {
                base64 = base64.split(",", 2)[1];
            }

            try {
                byte[] bytes = Base64.decode(base64, Base64.DEFAULT);
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                    ContentValues values = new ContentValues();
                    values.put(MediaStore.Images.Media.DISPLAY_NAME, filename);
                    values.put(MediaStore.Images.Media.MIME_TYPE, "image/png");
                    values.put(MediaStore.Images.Media.RELATIVE_PATH, Environment.DIRECTORY_PICTURES + "/Try On");
                    values.put(MediaStore.Images.Media.IS_PENDING, 1);

                    Uri uri = getContext().getContentResolver().insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values);
                    if (uri == null) {
                        call.reject("Could not create MediaStore entry");
                        return;
                    }
                    try (OutputStream out = getContext().getContentResolver().openOutputStream(uri)) {
                        if (out == null) {
                            call.reject("Could not open output stream");
                            return;
                        }
                        out.write(bytes);
                    }
                    values.clear();
                    values.put(MediaStore.Images.Media.IS_PENDING, 0);
                    getContext().getContentResolver().update(uri, values, null, null);

                    JSObject res = new JSObject();
                    res.put("savedTo", "Pictures/Try On/" + filename);
                    res.put("uri", uri.toString());
                    call.resolve(res);
                } else {
                    File dir = new File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_PICTURES), "Try On");
                    if (!dir.exists()) dir.mkdirs();
                    File outFile = new File(dir, filename);
                    try (FileOutputStream fos = new FileOutputStream(outFile)) {
                        fos.write(bytes);
                    }
                    MediaScannerConnection.scanFile(getContext(), new String[]{outFile.getAbsolutePath()}, null, null);

                    JSObject res = new JSObject();
                    res.put("savedTo", outFile.getAbsolutePath());
                    res.put("uri", Uri.fromFile(outFile).toString());
                    call.resolve(res);
                }
            } catch (Exception e) {
                call.reject("Save failed: " + e.getMessage(), e);
            }
        }
    }
}
