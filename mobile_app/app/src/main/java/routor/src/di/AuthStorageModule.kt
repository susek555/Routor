package routor.src.di

import android.content.Context
import dagger.Module
import dagger.Provides
import dagger.hilt.InstallIn
import dagger.hilt.android.qualifiers.ApplicationContext
import dagger.hilt.components.SingletonComponent
import routor.src.data.token.SessionManager
import routor.src.data.token.TinkTokenStorage
import routor.src.data.token.TokenStorage
import javax.inject.Singleton

@Module
@InstallIn(SingletonComponent::class)
object AuthStorageModule {

    @Provides
    @Singleton
    fun provideTokenStorage(
        @ApplicationContext context: Context,
    ): TokenStorage = TinkTokenStorage(context)

    @Provides
    @Singleton
    fun provideSessionManager(
        tokenStorage: TokenStorage,
    ): SessionManager = SessionManager(tokenStorage)
}