package com.jobquest.cats

import android.app.Application
import android.content.Context
import com.jobquest.cats.data.AppDatabase
import com.jobquest.cats.data.SettingsStore
import com.jobquest.cats.focus.AllowListRepository
import com.jobquest.cats.focus.FocusNotifications
import com.jobquest.cats.focus.FocusRepository
import com.jobquest.cats.net.HuntRepository
import com.jobquest.cats.net.JobQuestClient
import com.jobquest.cats.net.RadarNotifications
import com.jobquest.cats.net.SyncRepository
import com.jobquest.cats.net.SyncWorker

/** Manual dependency wiring - one module does not need a DI framework. */
class AppContainer(context: Context) {
    val settings = SettingsStore(context)
    val database = AppDatabase.build(context)
    val client = JobQuestClient(settings)
    val hunt = HuntRepository(client, database.cache())
    val sync = SyncRepository(context, database, client, settings)
    val focus = FocusRepository(context, database)
    val allowList = AllowListRepository(context, database, settings, sync)
}

class JobQuestApp : Application() {
    lateinit var container: AppContainer
        private set

    override fun onCreate() {
        super.onCreate()
        container = AppContainer(this)
        FocusNotifications.createChannels(this)
        RadarNotifications.createChannels(this)
        SyncWorker.schedule(this)
        SyncWorker.runSoon(this)
    }
}

val Context.container: AppContainer
    get() = (applicationContext as JobQuestApp).container
