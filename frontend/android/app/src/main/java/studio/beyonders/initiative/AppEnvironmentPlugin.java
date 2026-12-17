package studio.beyonders.initiative;

import android.Manifest;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.ConnectivityManager;
import android.net.LinkProperties;
import android.net.Network;
import android.net.NetworkCapabilities;
import android.net.RouteInfo;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.security.NetworkSecurityPolicy;
import com.android.billingclient.api.BillingClient;
import com.android.billingclient.api.BillingClientStateListener;
import com.android.billingclient.api.BillingResult;
import com.android.billingclient.api.GetBillingConfigParams;
import com.android.billingclient.api.PendingPurchasesParams;
import com.getcapacitor.JSObject;
import com.getcapacitor.PermissionState;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import com.getcapacitor.annotation.Permission;
import com.getcapacitor.annotation.PermissionCallback;
import com.google.android.play.core.review.ReviewManager;
import com.google.android.play.core.review.ReviewManagerFactory;
import java.net.Inet6Address;
import java.net.InetAddress;
import java.net.UnknownHostException;
import java.util.List;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * Facts about this install that the web layer cannot see: which app installed it (Google Play
 * is "com.android.vending"), so an update prompt can send a Play install to Play, and whether
 * this build may reach plain-HTTP servers, which only a debug build does. For a Play install it
 * also reports the country of the person's Play billing account, which decides whether the app
 * may link to the web for plans, and it can hand Play its review prompt. It also asks the person
 * for the phone's own network, which Android 17 keeps from an app until they allow it.
 */
@CapacitorPlugin(
    name = "AppEnvironment",
    permissions = @Permission(alias = AppEnvironmentPlugin.LOCAL_NETWORK, strings = { Manifest.permission.ACCESS_LOCAL_NETWORK })
)
public class AppEnvironmentPlugin extends Plugin {

    private static final String PLAY_STORE_INSTALLER = "com.android.vending";
    private static final long STORE_COUNTRY_TIMEOUT_MS = 5000;
    static final String LOCAL_NETWORK = "localNetwork";
    private static final int ANDROID_17 = 37;
    private static final long LOOKUP_TIMEOUT_SECONDS = 2;

    @PluginMethod
    public void get(PluginCall call) {
        JSObject result = new JSObject();
        String installer = installerPackage();
        if (installer != null) {
            result.put("installer", installer);
        }
        result.put("cleartextPermitted", NetworkSecurityPolicy.getInstance().isCleartextTrafficPermitted());
        call.resolve(result);
    }

    /**
     * Resolves {country} with the Play billing country (ISO 3166-1 alpha-2) for a Play install,
     * and {} for any other install, or when Play cannot say within the timeout.
     */
    @PluginMethod
    public void storeCountry(PluginCall call) {
        if (!PLAY_STORE_INSTALLER.equals(installerPackage())) {
            call.resolve(new JSObject());
            return;
        }

        AtomicBoolean finished = new AtomicBoolean(false);
        Handler mainHandler = new Handler(Looper.getMainLooper());
        BillingClient client;
        try {
            client = BillingClient.newBuilder(getContext())
                .setListener((billingResult, purchases) -> {})
                .enablePendingPurchases(PendingPurchasesParams.newBuilder().enableOneTimeProducts().build())
                .build();
        } catch (RuntimeException e) {
            call.resolve(new JSObject());
            return;
        }

        Runnable timeout = () -> finishStoreCountry(call, client, null, finished);
        mainHandler.postDelayed(timeout, STORE_COUNTRY_TIMEOUT_MS);

        try {
            client.startConnection(
                new BillingClientStateListener() {
                    @Override
                    public void onBillingSetupFinished(BillingResult setupResult) {
                        // The timeout already answered and closed the client.
                        if (finished.get()) {
                            return;
                        }
                        if (setupResult.getResponseCode() != BillingClient.BillingResponseCode.OK) {
                            mainHandler.removeCallbacks(timeout);
                            finishStoreCountry(call, client, null, finished);
                            return;
                        }
                        client.getBillingConfigAsync(
                            GetBillingConfigParams.newBuilder().build(),
                            (configResult, billingConfig) -> {
                                mainHandler.removeCallbacks(timeout);
                                String country = null;
                                if (configResult.getResponseCode() == BillingClient.BillingResponseCode.OK && billingConfig != null) {
                                    country = billingConfig.getCountryCode();
                                }
                                finishStoreCountry(call, client, country, finished);
                            }
                        );
                    }

                    @Override
                    public void onBillingServiceDisconnected() {
                        mainHandler.removeCallbacks(timeout);
                        finishStoreCountry(call, client, null, finished);
                    }
                }
            );
        } catch (RuntimeException e) {
            mainHandler.removeCallbacks(timeout);
            finishStoreCountry(call, client, null, finished);
        }
    }

    /**
     * Hands Google Play its in-app review prompt, for a Play install only. Play decides whether
     * it shows and never says whether it did or whether a review was left, so the call resolves
     * {} either way, once the prompt is gone or was never shown.
     */
    @PluginMethod
    public void requestReview(PluginCall call) {
        if (!PLAY_STORE_INSTALLER.equals(installerPackage()) || getActivity() == null) {
            call.resolve();
            return;
        }
        ReviewManager manager = ReviewManagerFactory.create(getContext());
        manager
            .requestReviewFlow()
            .addOnCompleteListener(request -> {
                if (!request.isSuccessful() || getActivity() == null) {
                    call.resolve();
                    return;
                }
                manager.launchReviewFlow(getActivity(), request.getResult()).addOnCompleteListener(flow -> call.resolve());
            });
    }

    /**
     * Resolves {blocked}: whether Android keeps the app from {host} because it is on the phone's
     * own network and the person has not allowed that. With {ask}, Android's prompt comes first;
     * after two refusals Android answers for the person without showing it.
     */
    @PluginMethod
    public void localNetwork(PluginCall call) {
        String host = call.getString("host");
        if (host == null) {
            call.reject("host is required");
            return;
        }
        if (Build.VERSION.SDK_INT < ANDROID_17 || getPermissionState(LOCAL_NETWORK) == PermissionState.GRANTED) {
            resolveBlocked(call, false);
            return;
        }
        // Bounded, as the app waits for this before it opens.
        CompletableFuture.supplyAsync(() -> onLocalNetwork(host))
            .completeOnTimeout(false, LOOKUP_TIMEOUT_SECONDS, TimeUnit.SECONDS)
            .thenAccept(local -> {
                if (local && Boolean.TRUE.equals(call.getBoolean("ask", false))) {
                    requestPermissionForAlias(LOCAL_NETWORK, call, "localNetworkAnswered");
                } else {
                    resolveBlocked(call, local);
                }
            })
            .exceptionally(error -> {
                call.reject("The local network could not be checked");
                return null;
            });
    }

    @PermissionCallback
    private void localNetworkAnswered(PluginCall call) {
        resolveBlocked(call, getPermissionState(LOCAL_NETWORK) != PermissionState.GRANTED);
    }

    private static void resolveBlocked(PluginCall call, boolean blocked) {
        JSObject result = new JSObject();
        result.put("blocked", blocked);
        call.resolve(result);
    }

    /**
     * Whether {host} is on the phone's own network, as Android 17 counts it: a private or
     * link-local address, or one the network reaches without a router.
     */
    private boolean onLocalNetwork(String host) {
        // Android looks these up on the local network itself.
        if (host.endsWith(".local")) {
            return true;
        }
        ConnectivityManager connectivity = getContext().getSystemService(ConnectivityManager.class);
        Network network = connectivity.getActiveNetwork();
        LinkProperties link = connectivity.getLinkProperties(network);
        NetworkCapabilities capabilities = connectivity.getNetworkCapabilities(network);
        // A VPN's routes lead into the VPN, which Android does not count as local.
        boolean ownRoutes = link != null && capabilities != null && !capabilities.hasTransport(NetworkCapabilities.TRANSPORT_VPN);
        List<RouteInfo> routes = ownRoutes ? link.getRoutes() : List.of();
        try {
            for (InetAddress address : InetAddress.getAllByName(host)) {
                if (
                    address.isSiteLocalAddress() ||
                    address.isLinkLocalAddress() ||
                    isUniqueLocal(address) ||
                    routes.stream().anyMatch(route -> !route.hasGateway() && !route.isDefaultRoute() && route.matches(address))
                ) {
                    return true;
                }
            }
        } catch (UnknownHostException e) {
            // No address, so nothing to ask about.
        }
        return false;
    }

    /** IPv6's private range, fc00::/7, which isSiteLocalAddress() leaves out. */
    private static boolean isUniqueLocal(InetAddress address) {
        return address instanceof Inet6Address && (address.getAddress()[0] & 0xfe) == 0xfc;
    }

    /** Opens the phone's settings for this app, where a refused permission is allowed. */
    @PluginMethod
    public void openSettings(PluginCall call) {
        getContext().startActivity(
            new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", getContext().getPackageName(), null))
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        );
        call.resolve();
    }

    /** Resolves the call once, whichever of the answer, a failure or the timeout comes first. */
    private void finishStoreCountry(PluginCall call, BillingClient client, String country, AtomicBoolean finished) {
        if (!finished.compareAndSet(false, true)) {
            return;
        }
        JSObject result = new JSObject();
        if (country != null && !country.isEmpty()) {
            result.put("country", country);
        }
        call.resolve(result);
        try {
            client.endConnection();
        } catch (RuntimeException e) {
            // The connection is already gone.
        }
    }

    @SuppressWarnings("deprecation")
    private String installerPackage() {
        PackageManager packageManager = getContext().getPackageManager();
        String packageName = getContext().getPackageName();
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                return packageManager.getInstallSourceInfo(packageName).getInstallingPackageName();
            }
            return packageManager.getInstallerPackageName(packageName);
        } catch (PackageManager.NameNotFoundException | IllegalArgumentException e) {
            return null;
        }
    }
}
