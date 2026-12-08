package com.jobquest.cats

import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.annotation.DrawableRes
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.jobquest.cats.ui.components.Muted
import com.jobquest.cats.ui.focus.HomeScreen
import com.jobquest.cats.ui.hunt.HuntScreen
import com.jobquest.cats.ui.settings.SettingsScreen
import com.jobquest.cats.ui.theme.JobQuestTheme
import com.jobquest.cats.ui.theme.Jq
import kotlinx.coroutines.flow.first

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // The app is always dark, so ask for light status-bar icons regardless of system theme.
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.dark(android.graphics.Color.TRANSPARENT),
            navigationBarStyle = SystemBarStyle.dark(android.graphics.Color.TRANSPARENT),
        )
        NavRequests.fromIntent(intent)
        setContent {
            JobQuestTheme { AppShell() }
        }
    }

    // singleTop: a notification tap while the app is open lands here instead of in onCreate.
    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        NavRequests.fromIntent(intent)
    }
}

enum class Destination(val label: String, @DrawableRes val icon: Int) {
    Home("Focus", R.drawable.ic_nav_focus),
    Hunt("Hunt", R.drawable.ic_nav_hunt),
    Settings("Settings", R.drawable.ic_nav_settings),
}

@Composable
private fun AppShell() {
    // Home works without the laptop, so it's where the app opens.
    var destination by rememberSaveable { mutableStateOf(Destination.Home) }
    // A notification tap asks for a Hunt tab; the tab itself is picked inside HuntScreen.
    val request by NavRequests.pending.collectAsState()
    LaunchedEffect(request) {
        if (request?.startsWith("hunt/") == true) destination = Destination.Hunt
    }

    Scaffold(
        containerColor = Jq.bg,
        bottomBar = {
            NavigationBar(containerColor = Jq.panel) {
                Destination.entries.forEach { d ->
                    NavigationBarItem(
                        selected = destination == d,
                        onClick = { destination = d },
                        icon = { Icon(painterResource(d.icon), contentDescription = null, modifier = Modifier.size(24.dp)) },
                        label = { Text(d.label) },
                    )
                }
            }
        },
    ) { padding ->
        Box(Modifier.padding(padding).fillMaxSize()) {
            when (destination) {
                Destination.Home -> HomeScreen()
                Destination.Hunt -> HuntScreen()
                Destination.Settings -> SettingsScreen()
            }
        }
    }
}

