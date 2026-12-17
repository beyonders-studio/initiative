package studio.beyonders.initiative;

import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.AtomicFile;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileNotFoundException;
import java.io.FileOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.KeyStore;
import java.security.ProviderException;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/**
 * Keeps one value for the web layer, the account's credentials, in a file encrypted under a key
 * that never leaves the phone's Keystore. The file is one Android leaves out of backups.
 */
@CapacitorPlugin(name = "SecureStorage")
public class SecureStoragePlugin extends Plugin {

    private static final String KEYSTORE = "AndroidKeyStore";
    private static final String KEY_ALIAS = "initiative-credentials";
    private static final String CIPHER = "AES/GCM/NoPadding";
    private static final int IV_BYTES = 12;
    private static final int TAG_BITS = 128;

    /** Resolves {value}, or {} when nothing is kept. */
    @PluginMethod
    public void get(PluginCall call) {
        JSObject result = new JSObject();
        try {
            byte[] kept = file().readFully();
            Cipher cipher = Cipher.getInstance(CIPHER);
            cipher.init(Cipher.DECRYPT_MODE, key(), new GCMParameterSpec(TAG_BITS, kept, 0, IV_BYTES));
            result.put("value", new String(cipher.doFinal(kept, IV_BYTES, kept.length - IV_BYTES), StandardCharsets.UTF_8));
        } catch (FileNotFoundException e) {
            // Nothing is kept yet.
        } catch (GeneralSecurityException | IOException | RuntimeException e) {
            call.reject("The credentials could not be read", e);
            return;
        }
        call.resolve(result);
    }

    @PluginMethod
    public void set(PluginCall call) {
        String value = call.getString("value");
        if (value == null) {
            call.reject("value is required");
            return;
        }
        try {
            byte[] encrypted;
            try {
                encrypted = encrypt(value);
            } catch (GeneralSecurityException | ProviderException e) {
                // A phone can stop accepting a key it made, so a new one takes its place.
                keyStore().deleteEntry(KEY_ALIAS);
                encrypted = encrypt(value);
            }
            write(encrypted);
        } catch (GeneralSecurityException | IOException | RuntimeException e) {
            call.reject("The credentials could not be kept", e);
            return;
        }
        call.resolve();
    }

    /** The IV the Keystore picked for this write, then the encrypted value. */
    private static byte[] encrypt(String value) throws GeneralSecurityException, IOException {
        Cipher cipher = Cipher.getInstance(CIPHER);
        cipher.init(Cipher.ENCRYPT_MODE, key());
        ByteArrayOutputStream encrypted = new ByteArrayOutputStream();
        encrypted.write(cipher.getIV());
        encrypted.write(cipher.doFinal(value.getBytes(StandardCharsets.UTF_8)));
        return encrypted.toByteArray();
    }

    private static SecretKey key() throws GeneralSecurityException, IOException {
        SecretKey existing = (SecretKey) keyStore().getKey(KEY_ALIAS, null);
        if (existing != null) {
            return existing;
        }
        KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, KEYSTORE);
        generator.init(
            new KeyGenParameterSpec.Builder(KEY_ALIAS, KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build()
        );
        return generator.generateKey();
    }

    private static KeyStore keyStore() throws GeneralSecurityException, IOException {
        KeyStore store = KeyStore.getInstance(KEYSTORE);
        store.load(null);
        return store;
    }

    private AtomicFile file() {
        return new AtomicFile(new File(getContext().getNoBackupFilesDir(), "credentials"));
    }

    private void write(byte[] content) throws IOException {
        AtomicFile file = file();
        FileOutputStream output = file.startWrite();
        try {
            output.write(content);
            file.finishWrite(output);
        } catch (IOException e) {
            file.failWrite(output);
            throw e;
        }
    }
}
